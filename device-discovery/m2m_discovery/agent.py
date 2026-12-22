"""Device-side agent: connect, say who this machine is, keep the registration alive.
Standard library only, Python 3.8+. Copy the m2m_discovery folder to the device and run
    python3 -m m2m_discovery.agent --host <broker> --device <id> --password-file <file>
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import signal
import sys
import time
import uuid

from m2m_discovery import inventory, protocol as P
from m2m_discovery.mqtt_min import Client, MQTTError


def log(event, **fields):
    print(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          event=event, **fields), ensure_ascii=False), flush=True)


class Agent:
    def __init__(self, client, device, facts, ttl=60, cse=P.CSE_ID, clock=lambda: datetime.now(timezone.utc)):
        self.client, self.device, self.facts, self.ttl, self.cse, self.clock = client, device, facts, ttl, cse, clock
        self.registered = None
        self.pending = {}
        self.skew = timedelta(0)   # registry clock minus ours, learned from a rejection
        self.corrections = 0

    def now(self):
        return self.clock() + self.skew

    def _send(self, topic, message, purpose):
        self.pending[message["rqi"]] = purpose
        self.client.publish(topic, P.encode(message), qos=1)

    def start(self):
        self.client.subscribe(P.device_subscriptions(self.device, self.cse))
        self.client.publish(P.presence_topic(self.device), b"online", qos=1, retain=True)
        self.register()

    def register(self):
        poa = ["mqtt://" + self.client.local_address]
        message = P.register_request(self.device, uuid.uuid4().hex, self.facts,
                                     P.expiration(self.now(), self.ttl), poa)
        message["to"] = self.cse
        self._send(P.reg_req_topic(self.device, self.cse), message, "register")
        log("REGISTER_SENT", device=self.device, dty=self.facts["dvi"]["dty"], mod=self.facts["dvi"]["mod"])

    def refresh(self):
        message = P.refresh_request(self.device, uuid.uuid4().hex, P.expiration(self.now(), self.ttl))
        message["to"] = self.cse + "/" + self.device
        self._send(P.req_topic(self.device, self.cse), message, "refresh")

    def _correct_clock(self, cse_time):
        """A lifetime is an absolute time, so a device clock that is off makes every registration
        fail. Learn the offset from the registry's own clock and retry — at most twice, so a
        rejection for any other reason cannot turn into a loop."""
        if not cse_time or self.corrections >= 2:
            return False
        try:
            offset = P.parse_timestamp(cse_time) - self.clock()
        except ValueError:
            return False
        if abs(offset.total_seconds()) < 2:
            return False
        self.skew = offset
        self.corrections += 1
        log("CLOCK_CORRECTED", device=self.device, offset_seconds=round(offset.total_seconds(), 1))
        return True

    def on_message(self, topic, raw):
        if topic == P.PROBE_TOPIC:
            log("PROBE_RECEIVED", device=self.device)
            self.register()
            return
        try:
            message = P.decode(raw)
        except ValueError:
            return
        purpose = self.pending.pop(message.get("rqi"), None)
        rsc = message.get("rsc")
        if purpose == "register":
            if rsc == P.RSC_CREATED:
                self.registered = message["pc"]
                ae = message["pc"]["m2m:ae"]
                log("REGISTERED", device=self.device, ri=ae["ri"], et=ae["et"],
                    data_topic=message["pc"].get("keti:link", {}).get("dataTopic"))
            else:
                self.registered = None
                pc = message.get("pc") or {}
                log("REGISTRATION_REJECTED", device=self.device, rsc=rsc, reason=pc.get("m2m:dbg"))
                if self._correct_clock(pc.get("keti:now")):
                    self.register()
        elif purpose == "refresh":
            if rsc == P.RSC_UPDATED:
                log("REFRESHED", device=self.device, et=message["pc"]["m2m:ae"]["et"])
            elif rsc == P.RSC_NOT_FOUND:
                # The registry forgot us (restart without state, or we expired): introduce ourselves again.
                log("REGISTRATION_LOST", device=self.device)
                self.register()

    def run(self, stop, interval=None):
        """Refresh at a third of the lifetime so two refreshes may be lost before expiry."""
        interval = interval or max(1.0, self.ttl / 3.0)
        self.start()
        next_refresh = time.monotonic() + interval
        while not stop():
            for topic, raw, _ in self.client.poll(0.5):
                self.on_message(topic, raw)
            if time.monotonic() >= next_refresh:
                next_refresh = time.monotonic() + interval
                if self.registered:
                    self.refresh()
                else:
                    self.register()

    def leave(self):
        """Graceful exit: delete the registration and say offline ourselves (no Last Will on clean close)."""
        message = P.deregister_request(self.device, uuid.uuid4().hex)
        message["to"] = self.cse + "/" + self.device
        self.client.publish(P.req_topic(self.device, self.cse), P.encode(message), qos=1)
        self.client.publish(P.presence_topic(self.device), b"offline", qos=1, retain=True)
        self.client.disconnect()
        log("DEREGISTERED", device=self.device)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=18886)
    parser.add_argument("--device", required=True, help="device ID = broker login (lowercase, digits, '-')")
    parser.add_argument("--password-file", type=Path, help="file holding the broker password for this device")
    parser.add_argument("--cse", default=P.CSE_ID)
    parser.add_argument("--ttl", type=int, default=60, help="registration lifetime in seconds")
    parser.add_argument("--keepalive", type=int, default=10)
    parser.add_argument("--print-inventory", action="store_true", help="show what would be reported and exit")
    parser.add_argument("--pid-file", type=Path, help="write this process's pid here (removed on exit)")
    args = parser.parse_args(argv)
    if not P.ID.match(args.device):
        parser.error("--device must be a lowercase ID of 1..63 characters")
    facts = inventory.collect()
    if args.print_inventory:
        print(json.dumps(facts, indent=2, ensure_ascii=False))
        return 0
    password = args.password_file.read_text().strip() if args.password_file else os.environ.get("M2M_PASSWORD")
    stopping = []
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stopping.append(1))
    if args.pid_file:
        args.pid_file.write_text(str(os.getpid()))
    try:
        return _loop(args, facts, password, stopping)
    finally:
        if args.pid_file and args.pid_file.exists() and args.pid_file.read_text().strip() == str(os.getpid()):
            args.pid_file.unlink()


def _loop(args, facts, password, stopping):
    backoff = 1
    while not stopping:
        try:
            client = Client(args.host, args.port, "agent-" + args.device, username=args.device, password=password,
                            will=(P.presence_topic(args.device), b"offline", 1, True), keepalive=args.keepalive)
        except (OSError, MQTTError) as exc:
            log("CONNECT_FAILED", device=args.device, reason=str(exc), retry_in=backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)
            continue
        backoff = 1
        log("CONNECTED", device=args.device, broker="%s:%d" % (args.host, args.port), local=client.local_address)
        agent = Agent(client, args.device, facts, ttl=args.ttl, cse=args.cse)
        try:
            agent.run(lambda: bool(stopping))
            agent.leave()
        except (OSError, MQTTError) as exc:
            log("CONNECTION_LOST", device=args.device, reason=str(exc))
            time.sleep(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
