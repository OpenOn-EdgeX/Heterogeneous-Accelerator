"""Registry service: listens for device registrations on MQTT, keeps the device table,
serves it read-only over HTTP (GET /api/v1/devices, /api/v1/devices/<id>, /api/v1/events)."""
import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time

from m2m_discovery import protocol as P
from m2m_discovery.mqtt_min import Client, MQTTError
from m2m_discovery.registry import Registry


def log(event, **fields):
    print(json.dumps(dict(time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          event=event, **fields), ensure_ascii=False), flush=True)


def make_handler(registry):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = self.path.split("?", 1)[0].rstrip("/")
            snap = registry.snapshot()
            if path == "/healthz":
                body = dict(ok=True)
            elif path == "/api/v1/devices":
                body = {k: snap[k] for k in ("cse", "generated_at", "counts", "devices")}
                # Common fields the console checks on every KETI API.
                body.update(source="keti-device-registry", schema_version="v1",
                            as_of=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            elif path == "/api/v1/events":
                body = dict(events=snap["events"])
            elif path.startswith("/api/v1/devices/"):
                name = path.rsplit("/", 1)[1]
                found = [d for d in snap["devices"] if d["aei"] == name]
                if not found:
                    return self._send(404, dict(error="unknown device"))
                body = dict(found[0], events=[e for e in snap["events"] if e["device"] == name])
            else:
                return self._send(404, dict(error="not found"))
            self._send(200, body)

        def _send(self, code, body):
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    return Handler


def serve(registry, client, stop, probe=True):
    client.subscribe(P.registry_subscriptions(registry.cse))
    log("REGISTRY_READY", cse=registry.cse, known_devices=len(registry.devices))
    if probe:
        # Devices that registered with an earlier registry process answer by registering again.
        client.publish(P.PROBE_TOPIC, P.encode(dict(fr=registry.cse)), qos=1)
        log("PROBE_SENT")
    seen = registry.seq
    while not stop():
        for topic, raw, _ in client.poll(0.5):
            for reply_topic, message in registry.handle(topic, raw):
                client.publish(reply_topic, P.encode(message), qos=1)
        registry.expire()
        fresh = registry.events_after(seen)
        for event in fresh:
            log(event["event"], **{k: v for k, v in event.items() if k not in ("event", "time", "seq")})
        if fresh:
            seen = fresh[-1]["seq"]
            registry.save()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18886)
    parser.add_argument("--username", default="registry")
    parser.add_argument("--password-file", type=Path)
    parser.add_argument("--cse", default=P.CSE_ID)
    parser.add_argument("--state", type=Path, default=Path("data/registry.json"))
    parser.add_argument("--http", default="127.0.0.1:18092", help="read API address, or 'off'")
    parser.add_argument("--max-ttl", type=int, default=3600)
    args = parser.parse_args(argv)
    args.state.parent.mkdir(parents=True, exist_ok=True)
    registry = Registry(args.state, cse=args.cse, max_ttl=args.max_ttl)
    password = args.password_file.read_text().strip() if args.password_file else os.environ.get("M2M_PASSWORD")
    stopping = []
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stopping.append(1))
    httpd = None
    if args.http != "off":
        host, port = args.http.rsplit(":", 1)
        httpd = ThreadingHTTPServer((host, int(port)), make_handler(registry))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        log("HTTP_READY", address=args.http)
    try:
        while not stopping:
            try:
                client = Client(args.host, args.port, "registry-" + args.cse, username=args.username,
                                password=password, keepalive=20)
                serve(registry, client, lambda: bool(stopping))
                client.disconnect()
            except (OSError, MQTTError) as exc:
                log("BROKER_CONNECTION_LOST", reason=str(exc))
                time.sleep(2)
    finally:
        registry.save()
        if httpd:
            httpd.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
