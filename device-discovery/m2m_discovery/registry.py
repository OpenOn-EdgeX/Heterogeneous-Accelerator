"""Device registry: pure state machine. handle() takes one MQTT message and returns the
messages to publish; nothing here touches the network, so every rule is unit-testable."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading

from m2m_discovery import protocol as P

MAX_EVENTS = 500
MAX_DEVICES = 1000


class Registry:
    def __init__(self, path=None, cse=P.CSE_ID, max_ttl=3600, data_topic="m2m/images/%s"):
        self.path = Path(path) if path else None
        self.cse, self.max_ttl, self.data_topic = cse, max_ttl, data_topic
        self.lock = threading.Lock()
        self.devices, self.events = {}, []
        if self.path and self.path.exists():
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.devices, self.events = saved.get("devices", {}), saved.get("events", [])
            for device in self.devices.values():
                # Presence seen by a previous process is stale until the broker replays the retained state.
                device["presence"] = "unknown"
        self.seq = max((e.get("seq", 0) for e in self.events), default=0)

    # -- views ----------------------------------------------------------------
    @staticmethod
    def state_of(device, now):
        if device.get("deregistered"):
            return "deregistered"
        if P.parse_timestamp(device["et"]) <= now:
            return "expired"
        return {"online": "online", "offline": "offline"}.get(device.get("presence"), "unknown")

    def snapshot(self, now=None):
        now = now or datetime.now(timezone.utc)
        with self.lock:
            devices = [dict(d, state=self.state_of(d, now)) for d in self.devices.values()]
            events = list(self.events)
        devices.sort(key=lambda d: d["aei"])
        counts = {}
        for d in devices:
            counts[d["state"]] = counts.get(d["state"], 0) + 1
        return dict(cse=self.cse, generated_at=P.timestamp(now), counts=counts, devices=devices, events=events)

    def is_accepting(self, device_id, now=None):
        """A data path should take traffic only from a registered device that is online now."""
        now = now or datetime.now(timezone.utc)
        with self.lock:
            device = self.devices.get(device_id)
            return bool(device) and self.state_of(device, now) == "online"

    # -- persistence ----------------------------------------------------------
    def save(self):
        if not self.path:
            return
        with self.lock:
            body = json.dumps(dict(devices=self.devices, events=self.events), indent=2, sort_keys=True, ensure_ascii=False)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, self.path)

    def _event(self, now, kind, device, **fields):
        self.seq += 1
        self.events.append(dict(seq=self.seq, time=P.timestamp(now), event=kind, device=device, **fields))
        del self.events[:-MAX_EVENTS]

    def events_after(self, seq):
        with self.lock:
            return [e for e in self.events if e["seq"] > seq]

    # -- protocol -------------------------------------------------------------
    def handle(self, topic, raw, now=None):
        """Returns [(topic, message dict)] to publish (QoS 1, not retained)."""
        now = now or datetime.now(timezone.utc)
        with self.lock:
            if topic.startswith(P.PRESENCE_PREFIX):
                self._presence(topic[len(P.PRESENCE_PREFIX):], raw, now)
                return []
            origin = P.originator_of(topic, self.cse)
            if not origin:
                return []
            kind, device = origin
            reply_topic = (P.reg_resp_topic if kind == "reg_req" else P.resp_topic)(device, self.cse)
            rqi = None
            try:
                message = P.decode(raw)
                rqi = message.get("rqi")
                if not isinstance(rqi, str) or not 0 < len(rqi) <= 64:
                    rqi = None
                    raise ValueError("rqi required")
                # The broker ACL ties the topic segment to the login; the body must not claim another sender.
                if message.get("fr") != device:
                    raise ValueError("fr must match the originator in the topic")
                op = message.get("op")
                if kind == "reg_req":
                    if op != P.CREATE or message.get("ty") != P.TY_AE or message.get("to") != self.cse:
                        raise ValueError("reg_req carries CREATE <AE> addressed to the CSE")
                    return [(reply_topic, self._register(device, message, now))]
                if message.get("to") != self.cse + "/" + device:
                    return [(reply_topic, self._reject(now, device, rqi, P.RSC_NO_PRIVILEGE,
                                                       "a device may only address its own resource"))]
                if op == P.UPDATE:
                    return [(reply_topic, self._refresh(device, message, now))]
                if op == P.DELETE:
                    return [(reply_topic, self._deregister(device, rqi, now))]
                if op == P.RETRIEVE:
                    current = self.devices.get(device)
                    if not current or current.get("deregistered"):
                        return [(reply_topic, P.response(P.RSC_NOT_FOUND, rqi, reason="not registered"))]
                    return [(reply_topic, P.response(P.RSC_OK, rqi, {"m2m:ae": self._ae_view(current)}))]
                raise ValueError("unsupported op")
            except ValueError as exc:
                return [(reply_topic, self._reject(now, device, rqi or "unknown", P.RSC_BAD_REQUEST, str(exc)))]

    def _reject(self, now, device, rqi, rsc, reason):
        self._event(now, "REJECTED", device, rsc=rsc, reason=reason)
        message = P.response(rsc, rqi, reason=reason)
        # The registry clock, so a device whose own clock is off can correct itself and retry.
        message["pc"]["keti:now"] = P.timestamp(now)
        return message

    def _clamp(self, et, now):
        """Devices choose their lifetime, but never beyond max_ttl, and never in the past."""
        wanted = P.parse_timestamp(et)
        if wanted <= now:
            raise ValueError("et must be in the future")
        return min(et, P.expiration(now, self.max_ttl))

    @staticmethod
    def _ae_view(device):
        return {k: device[k] for k in ("ri", "rn", "aei", "api", "rr", "srv", "poa", "lbl", "ct", "lt", "et")}

    def _register(self, device, message, now):
        rqi = message["rqi"]
        ae, dvi, cap = P.validate_registration(message.get("pc"))
        if ae["rn"] != device:
            raise ValueError("m2m:ae.rn must equal the originator")
        et = self._clamp(ae["et"], now)
        previous = self.devices.get(device)
        if previous and previous["dvi"]["dlb"] != dvi["dlb"] and \
                self.state_of(previous, now) not in ("deregistered", "expired"):
            # Same ID, different hardware label, old registration still live: a second machine
            # is using this identity. Once the old one is gone the ID may move to new hardware.
            return self._reject(now, device, rqi, P.RSC_CONFLICT,
                                "device ID already registered with another hardware label")
        if not previous and len(self.devices) >= MAX_DEVICES:
            return self._reject(now, device, rqi, P.RSC_BAD_REQUEST, "registry full")
        stamp = P.timestamp(now)
        ri = "ae-" + hashlib.sha256((device + "/" + dvi["dlb"]).encode()).hexdigest()[:16]
        again = bool(previous) and self.state_of(previous, now) not in ("deregistered", "expired") \
            and previous["dvi"]["dlb"] == dvi["dlb"]
        entry = dict(ri=ri, rn=device, aei=device, api=ae["api"], rr=ae["rr"], srv=ae.get("srv", []),
                     poa=ae.get("poa", []), lbl=ae.get("lbl", []), ct=previous["ct"] if again else stamp,
                     lt=stamp, et=et, dvi=dvi, cap=cap, data_topic=self.data_topic % device,
                     # Registering proves the device is connected right now.
                     presence="online",
                     registrations=(previous or {}).get("registrations", 0) + 1)
        self.devices[device] = entry
        self._event(now, "REREGISTERED" if again else "REGISTERED", device, ri=ri, dty=dvi["dty"], mod=dvi["mod"])
        return P.response(P.RSC_CREATED, rqi, {"m2m:ae": self._ae_view(entry),
                                               "keti:link": dict(dataTopic=entry["data_topic"],
                                                                 presenceTopic=P.presence_topic(device))})

    def _refresh(self, device, message, now):
        rqi = message["rqi"]
        current = self.devices.get(device)
        if not current or current.get("deregistered") or self.state_of(current, now) == "expired":
            # An expired registration is gone: the device has to introduce itself again.
            return P.response(P.RSC_NOT_FOUND, rqi, reason="not registered or expired; register again")
        ae = (message.get("pc") or {}).get("m2m:ae")
        if not isinstance(ae, dict) or set(ae) != {"et"}:
            raise ValueError("UPDATE carries only m2m:ae.et")
        current.update(et=self._clamp(ae["et"], now), lt=P.timestamp(now))
        if current.get("presence") != "online":
            current["presence"] = "online"
            self._event(now, "ONLINE", device, by="refresh")
        return P.response(P.RSC_UPDATED, rqi, {"m2m:ae": dict(et=current["et"], lt=current["lt"])})

    def _deregister(self, device, rqi, now):
        current = self.devices.get(device)
        if not current or current.get("deregistered"):
            return P.response(P.RSC_NOT_FOUND, rqi, reason="not registered")
        current.update(deregistered=True, presence="offline", lt=P.timestamp(now))
        self._event(now, "DEREGISTERED", device)
        return P.response(P.RSC_DELETED, rqi)

    def _presence(self, device, raw, now):
        value = raw.decode("utf-8", "replace").strip()
        current = self.devices.get(device)
        if value not in ("online", "offline") or not current or current.get("deregistered"):
            return
        if current.get("presence") != value:
            current["presence"] = value
            self._event(now, value.upper(), device, by="presence")

    def expire(self, now=None):
        """Record registrations whose lifetime ran out since the last call."""
        now = now or datetime.now(timezone.utc)
        expired = []
        with self.lock:
            for name, device in self.devices.items():
                if not device.get("deregistered") and not device.get("expired_logged") \
                        and P.parse_timestamp(device["et"]) <= now:
                    device["expired_logged"] = True
                    self._event(now, "EXPIRED", name, et=device["et"])
                    expired.append(name)
                elif device.get("expired_logged") and P.parse_timestamp(device["et"]) > now:
                    device.pop("expired_logged")
        return expired
