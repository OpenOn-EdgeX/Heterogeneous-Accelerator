"""Failure scenarios on the real testbed (GPU·NPU host + two CSDs), with timings and evidence.
Assumes the broker, the registry service and the three agents are already running
(scripts/setup_broker.sh, service, scripts/install_agent.sh). Leaves them running again at the end.

    HOST_DEVICE=<이 호스트 장치 이름> \
    CSD1_SSH=<csd-01 ssh 대상> CSD1_BROKER=<csd-01이 보는 브로커 주소> \
    CSD2_SSH=<csd-02 ssh 대상> CSD2_BROKER=<csd-02가 보는 브로커 주소> \
    python3 scripts/verify_testbed.py --evidence <new folder>
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import signal
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent
API = "http://127.0.0.1:18092"


def need(name):
    value = os.environ.get(name)
    if not value:
        sys.exit("set %s (see the usage at the top of this file)" % name)
    return value


HOST = os.environ.get("HOST_DEVICE") or socket.gethostname().split(".")[0]
CSD1_SSH, CSD1_BROKER = need("CSD1_SSH"), need("CSD1_BROKER")
CSD2_SSH, CSD2_BROKER = need("CSD2_SSH"), need("CSD2_BROKER")
DEVICES = {HOST: ("local", "127.0.0.1"),
           "csd-01": (CSD1_SSH, CSD1_BROKER),
           "csd-02": (CSD2_SSH, CSD2_BROKER)}
REGISTRY_CMD = [sys.executable, "-u", "-m", "m2m_discovery.service", "--port", "18886",
                "--password-file", "run/secrets/registry.password", "--state", "data/registry.json",
                "--http", "127.0.0.1:18092"]


def get(path):
    with urlopen(API + path, timeout=5) as response:
        return json.loads(response.read())


def states():
    return {d["aei"]: d["state"] for d in get("/api/v1/devices")["devices"]}


def sh(*args, env=None):
    proc = subprocess.run(list(args), cwd=ROOT, capture_output=True, text=True, timeout=90,
                          env=dict(os.environ, **(env or {})))
    if proc.returncode:
        raise RuntimeError("%s failed: %s" % (" ".join(args), proc.stderr.strip() or proc.stdout.strip()))
    return proc.stdout


def wait_state(device, wanted, timeout, start=None):
    """Seconds from `start` (default: now) until the registry shows the state."""
    start = start or time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            if states().get(device) == wanted:
                return round(time.monotonic() - start, 1)
        except OSError:
            pass                                   # registry restarting
        time.sleep(0.2)
    raise TimeoutError("%s did not become %s within %ss (now %r)" % (device, wanted, timeout, states()))


def registry_pid():
    # Anchored on the interpreter so a shell whose command line merely mentions the service is not hit.
    out = subprocess.run(["pgrep", "-f", r"^\S*python3?\S* -u -m m2m_discovery[.]service "],
                         capture_output=True, text=True).stdout.split()
    return [int(p) for p in out]


def remote_python(target, code):
    """Run a Python snippet on a device with the agent package importable."""
    proc = subprocess.run(["ssh", "-n", target, "cd /opt/keti-discovery && python3 -c %s" % shlex.quote(code)],
                          capture_output=True, text=True, timeout=60)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    results = []

    def record(name, **fields):
        row = dict(scenario=name, at=datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields)
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)

    def snapshot(tag):
        (evidence / ("devices-%s.json" % tag)).write_text(json.dumps(get("/api/v1/devices"), indent=2, ensure_ascii=False))

    # 0. baseline: every device found, from its own report
    base = states()
    if base != {d: "online" for d in DEVICES}:
        raise SystemExit("start all three agents first; registry shows %r" % base)
    snapshot("0-baseline")
    record("baseline", devices=base)

    # 1. power cut on csd-02: no DISCONNECT, the broker publishes its Last Will
    t = time.monotonic()
    sh("scripts/stop_agent.sh", "csd-02", CSD2_SSH, env=dict(KILL="1"))
    signalled = round(time.monotonic() - t, 1)
    record("csd-02 SIGKILL -> offline (Last Will)", detect_s=wait_state("csd-02", "offline", 30, t),
           ssh_signal_s=signalled)
    snapshot("1-csd02-killed")
    sh("scripts/install_agent.sh", "csd-02", CSD2_SSH, CSD2_BROKER)
    record("csd-02 restarted -> online", detect_s=wait_state("csd-02", "online", 30))

    # 2. hung device on csd-01: TCP stays open but silent; only the keepalive timeout (1.5 x 10 s) can tell
    t = time.monotonic()
    sh("scripts/stop_agent.sh", "csd-01", CSD1_SSH, env=dict(PAUSE="1"))
    record("csd-01 SIGSTOP -> offline (keepalive timeout)", detect_s=wait_state("csd-01", "offline", 40, t))
    snapshot("2-csd01-frozen")
    t = time.monotonic()
    sh("scripts/stop_agent.sh", "csd-01", CSD1_SSH, env=dict(RESUME="1"))
    record("csd-01 SIGCONT -> reconnects, online", detect_s=wait_state("csd-01", "online", 40, t))

    # 3. graceful leave on the host: the agent deletes its own registration
    t = time.monotonic()
    sh("scripts/stop_agent.sh", HOST, "local")
    record("host SIGTERM -> deregistered", detect_s=wait_state(HOST, "deregistered", 20, t))
    sh("scripts/install_agent.sh", HOST, "local", "127.0.0.1")
    record("host restarted -> online", detect_s=wait_state(HOST, "online", 20))

    # 4. registry restart: state reloads as 'unknown', retained presence + probe bring devices back
    last_seq = max([e["seq"] for e in get("/api/v1/events")["events"]] or [0])
    pids = registry_pid()
    for pid in pids:
        os.kill(pid, signal.SIGTERM)
    time.sleep(2)
    log = (ROOT / "run" / "registry.log").open("a")
    started = time.monotonic()
    subprocess.Popen(REGISTRY_CMD, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    for device in DEVICES:
        wait_state(device, "online", 30)
    deadline = time.monotonic() + 10       # probe answers arrive right after the retained presence
    while True:
        events = [e for e in get("/api/v1/events")["events"] if e["event"] == "REREGISTERED" and e["seq"] > last_seq]
        if len({e["device"] for e in events}) == len(DEVICES) or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    record("registry restart -> all online again", stopped_pids=pids,
           all_online_s=round(time.monotonic() - started, 1),
           reregistered=sorted({e["device"] for e in events}))
    snapshot("4-after-registry-restart")

    # 5. security on the real network, from csd-02's own machine
    broker = "BROKER = %r\n" % CSD2_BROKER
    rc, out = remote_python(CSD2_SSH, broker + (
        "from m2m_discovery.mqtt_min import Client, MQTTError\n"
        "try:\n"
        "    Client(BROKER, 18886, 'x', username='csd-02', password='wrong'); print('ACCEPTED')\n"
        "except MQTTError as e: print('REFUSED', e)\n"
        "try:\n"
        "    Client(BROKER, 18886, 'y'); print('ACCEPTED')\n"
        "except MQTTError as e: print('REFUSED', e)\n"))
    record("wrong password / anonymous from csd-02", output=out.splitlines())
    rc, out = remote_python(CSD2_SSH, broker + (
        "import json, time\n"
        "from datetime import datetime, timezone\n"
        "from m2m_discovery import protocol as P, inventory\n"
        "from m2m_discovery.mqtt_min import Client\n"
        "c = Client(BROKER, 18886, 'spoof', username='csd-02', password=open('device.password').read().strip())\n"
        "facts = inventory.collect()\n"
        "m = P.register_request('csd-01', 'spoof-1', facts, P.expiration(datetime.now(timezone.utc), 60))\n"
        "try:\n"
        "    c.subscribe([P.reg_resp_topic('csd-01')]); print('SUBSCRIBE_OTHER_ACCEPTED')\n"
        "except Exception as e: print('SUBSCRIBE_OTHER_REFUSED', e)\n"
        "c.publish(P.reg_req_topic('csd-01'), P.encode(m))\n"
        "m2 = dict(m, fr='csd-01'); m2['pc'] = dict(m['pc']); m2['pc']['m2m:ae'] = dict(m['pc']['m2m:ae'], rn='csd-02')\n"
        "c.subscribe([P.reg_resp_topic('csd-02')])\n"
        "c.publish(P.reg_req_topic('csd-02'), P.encode(m2))\n"
        "got = c.poll(3)\n"
        "print(json.dumps([[t, json.loads(r).get('rsc'), json.loads(r).get('pc', {}).get('m2m:dbg')] for t, r, _ in got]))\n"
        "c.disconnect()\n"))
    replies = json.loads(out.splitlines()[-1]) if rc == 0 else out
    after = get("/api/v1/devices/csd-01")
    record("csd-02 impersonates csd-01", replies=replies,
           csd01_dlb_unchanged=after["dvi"]["dlb"], csd01_state=after["state"],
           note="topic for csd-01 is denied by the broker ACL (no reply); the body claiming csd-01 on its own topic gets 4000")

    snapshot("5-final")
    (evidence / "events.json").write_text(json.dumps(get("/api/v1/events"), indent=2, ensure_ascii=False))
    (evidence / "scenarios.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print("evidence:", evidence)


if __name__ == "__main__":
    main()
