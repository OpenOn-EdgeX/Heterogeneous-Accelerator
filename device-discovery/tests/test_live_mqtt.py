"""End-to-end over a real mosquitto broker: authentication, per-device ACL, Last Will,
clock correction and the read API. No fixtures: every message crosses TCP."""
from datetime import datetime, timedelta, timezone
import getpass
import json
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

from m2m_discovery import broker, protocol as P
from m2m_discovery.agent import Agent
from m2m_discovery.mqtt_min import Client, MQTTError
from m2m_discovery.registry import Registry
from m2m_discovery.service import make_handler, serve
from http.server import ThreadingHTTPServer

FACTS = dict(dvi=dict(dlb="hw-test-1", man="NGDSystems", mod="Newport", dty="csd", dvnm="node1"),
             cap=dict(arch="aarch64", cpu=dict(model="ARM", cores=4), memory_mb=5968,
                      gpus=[], npus=[], storage=[dict(name="ngd-blk", size_gb=6401.3)], cameras=[]),
             lbl=["dty:csd"])


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class LiveBroker:
    def __init__(self, folder, logins):
        self.folder, self.port = Path(folder), free_port()
        self.passwords = broker.write_config(self.folder, [("127.0.0.1", self.port)], logins,
                                             run_as=getpass.getuser())
        self.log = (self.folder / "broker.log").open("w")
        self.proc = subprocess.Popen(["mosquitto", "-c", str(self.folder / "mosquitto.conf")],
                                     stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 5
        while True:
            if self.proc.poll() is not None:
                raise RuntimeError("broker exited: " + (self.folder / "broker.log").read_text())
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=.2):
                    return
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError("broker startup")
                time.sleep(.1)

    def client(self, login, client_id=None, will=None):
        return Client("127.0.0.1", self.port, client_id or ("c-" + login), username=login,
                      password=self.passwords[login], will=will, keepalive=10)

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill(); self.proc.wait(timeout=5)
        self.log.close()


class RegistryThread:
    """Runs the real service loop against the real broker."""
    def __init__(self, live, registry):
        self.registry, self.stop = registry, []
        self.client = live.client("registry", client_id="registry-test")
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 5
        while not getattr(self, "ready", False) and time.monotonic() < deadline:
            time.sleep(.05)

    def _run(self):
        try:
            self.registry.client = self.client
            original = self.client.subscribe
            def subscribe(topics, qos=1):
                original(topics, qos)
                self.ready = True
            self.client.subscribe = subscribe
            serve(self.registry, self.client, lambda: bool(self.stop))
        except Exception as exc:          # surfaced by the test, not swallowed
            self.error = exc

    def wait_for(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.error:
                raise self.error
            value = predicate()
            if value:
                return value
            time.sleep(.1)
        raise AssertionError("condition not reached in %ss; events=%r" % (timeout, self.registry.snapshot()["events"]))

    def close(self):
        self.stop.append(1)
        self.thread.join(timeout=5)
        try:
            self.client.disconnect()
        except OSError:
            pass
        if self.error:
            raise self.error


class LiveDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.live = LiveBroker(self.folder.name, ["registry", "csd-01", "csd-02", "intruder"])
        self.addCleanup(self.live.close)
        self.registry = Registry(Path(self.folder.name) / "state.json", max_ttl=300)
        self.service = RegistryThread(self.live, self.registry)
        self.addCleanup(self.service.close)

    def device(self, name, facts=None, ttl=60, clock=None):
        client = self.live.client(name, client_id="agent-" + name,
                                  will=(P.presence_topic(name), b"offline", 1, True))
        agent = Agent(client, name, facts or FACTS, ttl=ttl,
                      clock=clock or (lambda: datetime.now(timezone.utc)))
        self.addCleanup(lambda: client.sock.close())
        return agent

    def pump(self, agent, seconds=2.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for topic, raw, _ in agent.client.poll(0.2):
                agent.on_message(topic, raw)
            if agent.registered:
                return agent.registered
        return agent.registered

    def test_unknown_login_and_wrong_password_are_refused(self):
        with self.assertRaises(MQTTError):
            Client("127.0.0.1", self.live.port, "c-x", username="ghost", password="whatever")
        with self.assertRaises(MQTTError):
            Client("127.0.0.1", self.live.port, "c-y", username="csd-01", password="wrong")

    def test_device_registers_over_real_mqtt_and_is_discoverable(self):
        agent = self.device("csd-01")
        agent.start()
        link = self.pump(agent)
        self.assertTrue(link, "no registration response")
        self.assertEqual(link["keti:link"]["dataTopic"], "m2m/images/csd-01")
        device = self.service.wait_for(lambda: self.registry.snapshot()["devices"])[0]
        self.assertEqual((device["state"], device["dvi"]["mod"]), ("online", "Newport"))
        self.assertEqual(device["cap"]["storage"][0]["name"], "ngd-blk")
        self.assertTrue(self.registry.is_accepting("csd-01"))

    def test_two_devices_appear_separately(self):
        for name, label in (("csd-01", "hw-test-1"), ("csd-02", "hw-test-2")):
            agent = self.device(name, dict(FACTS, dvi=dict(FACTS["dvi"], dlb=label, dvnm=name)))
            agent.start()
            self.assertTrue(self.pump(agent), "%s did not register" % name)
        devices = self.service.wait_for(lambda: self.registry.snapshot()["devices"]
                                        if len(self.registry.snapshot()["devices"]) == 2 else None)
        self.assertEqual([d["aei"] for d in devices], ["csd-01", "csd-02"])

    def test_broker_acl_stops_a_device_impersonating_another(self):
        intruder = self.live.client("intruder")
        self.addCleanup(intruder.sock.close)
        message = P.register_request("csd-01", "x1", FACTS, P.expiration(datetime.now(timezone.utc), 60))
        # Mosquitto drops a publish the ACL denies; the connection stays up and nothing registers.
        intruder.publish(P.reg_req_topic("csd-01"), P.encode(message), qos=1)
        time.sleep(1.5)
        self.assertEqual(self.registry.snapshot()["devices"], [])
        self.assertEqual(intruder.poll(0.3), [])

    def test_last_will_marks_the_device_offline_when_it_drops(self):
        agent = self.device("csd-01")
        agent.start()
        self.assertTrue(self.pump(agent))
        self.service.wait_for(lambda: self.registry.is_accepting("csd-01"))
        agent.client.abort()        # power loss: no DISCONNECT, so the broker sends the Last Will
        state = self.service.wait_for(
            lambda: self.registry.snapshot()["devices"][0]["state"] == "offline", timeout=20)
        self.assertTrue(state)
        self.assertFalse(self.registry.is_accepting("csd-01"))
        self.assertIn("OFFLINE", [e["event"] for e in self.registry.snapshot()["events"]])

    def test_graceful_exit_deregisters(self):
        agent = self.device("csd-01")
        agent.start()
        self.assertTrue(self.pump(agent))
        agent.leave()
        self.service.wait_for(lambda: self.registry.snapshot()["devices"][0]["state"] == "deregistered")

    def test_refresh_keeps_a_short_lifetime_alive_then_expiry_is_recorded(self):
        agent = self.device("csd-01", ttl=6)
        stop = []
        thread = threading.Thread(target=agent.run, args=(lambda: bool(stop), 1.0), daemon=True)
        thread.start()
        self.addCleanup(lambda: (stop.append(1), thread.join(timeout=5)))
        self.service.wait_for(lambda: "REFRESHED" in [e["event"] for e in self.registry.snapshot()["events"]]
                              or self.registry.snapshot()["devices"] and
                              P.parse_timestamp(self.registry.snapshot()["devices"][0]["et"]) >
                              datetime.now(timezone.utc) + timedelta(seconds=4), timeout=15)
        time.sleep(3)
        self.assertEqual(self.registry.snapshot()["devices"][0]["state"], "online")
        stop.append(1); thread.join(timeout=5)
        agent.client.abort()
        self.service.wait_for(lambda: self.registry.snapshot()["devices"][0]["state"] in ("expired", "offline"),
                              timeout=20)

    def test_device_with_a_wrong_clock_corrects_itself_and_registers(self):
        behind = lambda: datetime.now(timezone.utc) - timedelta(minutes=10)
        agent = self.device("csd-01", ttl=60, clock=behind)
        agent.start()
        self.assertTrue(self.pump(agent, seconds=4), "clock-skewed device never registered")
        self.assertGreater(agent.skew.total_seconds(), 500)
        self.assertEqual(self.registry.snapshot()["devices"][0]["state"], "online")
        self.assertIn("REJECTED", [e["event"] for e in self.registry.snapshot()["events"]])

    def test_probe_makes_a_running_device_register_again(self):
        agent = self.device("csd-01")
        agent.start()
        self.assertTrue(self.pump(agent))
        prober = self.live.client("registry", client_id="registry-prober")   # own connection: a Client is single-threaded
        self.addCleanup(prober.sock.close)
        prober.publish(P.PROBE_TOPIC, P.encode(dict(fr=P.CSE_ID)), qos=1)
        agent.registered = None
        self.assertTrue(self.pump(agent, seconds=4), "device ignored the probe")
        self.assertIn("REREGISTERED", [e["event"] for e in self.registry.snapshot()["events"]])

    def test_read_api_serves_the_registry(self):
        agent = self.device("csd-01")
        agent.start()
        self.assertTrue(self.pump(agent))
        self.service.wait_for(lambda: self.registry.snapshot()["devices"])
        httpd = ThreadingHTTPServer(("127.0.0.1", free_port()), make_handler(self.registry))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        base = "http://127.0.0.1:%d" % httpd.server_address[1]
        with urlopen(base + "/api/v1/devices", timeout=5) as response:
            body = json.loads(response.read())
        self.assertEqual(body["counts"], {"online": 1})
        self.assertEqual(body["devices"][0]["dvi"]["dty"], "csd")
        with urlopen(base + "/api/v1/devices/csd-01", timeout=5) as response:
            one = json.loads(response.read())
        self.assertEqual([e["event"] for e in one["events"]], ["REGISTERED"])


if __name__ == "__main__":
    unittest.main()
