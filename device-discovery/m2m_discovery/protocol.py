"""Discovery messages. Transport is plain MQTT 3.1.1; topics and JSON bodies follow the
shape of the oneM2M MQTT binding (TS-0010 topics, TS-0004 primitives and short names).
Not a certified oneM2M implementation: see README "표준과 다른 점"."""
from datetime import datetime, timedelta, timezone
import json
import re

CSE_ID = "keti-edge-cse"
RELEASE = "3"
MAX_MESSAGE = 64 * 1024
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\Z")

# oneM2M operations and response status codes (TS-0004)
CREATE, RETRIEVE, UPDATE, DELETE = 1, 2, 3, 4
RSC_OK, RSC_CREATED, RSC_DELETED, RSC_UPDATED = 2000, 2001, 2002, 2004
RSC_BAD_REQUEST, RSC_NOT_FOUND, RSC_NO_PRIVILEGE, RSC_CONFLICT = 4000, 4004, 4103, 4105
TY_AE = 2

PRESENCE_PREFIX = "keti/presence/"       # retained "online"/"offline"; offline is the Last Will
PROBE_TOPIC = "keti/discovery/probe"     # registry → all devices: "register again"
DEVICE_TYPES = ("csd", "accelerator-server", "camera", "edge-node")


def reg_req_topic(device, cse=CSE_ID): return "/oneM2M/reg_req/%s/%s/json" % (device, cse)
def reg_resp_topic(device, cse=CSE_ID): return "/oneM2M/reg_resp/%s/%s/json" % (device, cse)
def req_topic(device, cse=CSE_ID): return "/oneM2M/req/%s/%s/json" % (device, cse)
def resp_topic(device, cse=CSE_ID): return "/oneM2M/resp/%s/%s/json" % (device, cse)
def presence_topic(device): return PRESENCE_PREFIX + device


def registry_subscriptions(cse=CSE_ID):
    return ["/oneM2M/reg_req/+/%s/json" % cse, "/oneM2M/req/+/%s/json" % cse, PRESENCE_PREFIX + "+"]


def device_subscriptions(device, cse=CSE_ID):
    return [reg_resp_topic(device, cse), resp_topic(device, cse), PROBE_TOPIC]


def timestamp(moment):
    """oneM2M absolute time: basic ISO 8601 in UTC."""
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S")


def parse_timestamp(text):
    if not isinstance(text, str):
        raise ValueError("timestamp must be a string")
    return datetime.strptime(text, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)


def expiration(now, ttl_seconds):
    return timestamp(now + timedelta(seconds=ttl_seconds))


def register_request(device, rqi, inventory, et, poa=()):
    """CREATE <AE>: who the device is (m2m:dvi) and what it has (keti:cap)."""
    return dict(op=CREATE, to=CSE_ID, fr=device, rqi=rqi, ty=TY_AE, rvi=RELEASE, pc={
        "m2m:ae": dict(rn=device, api="N" + inventory["dvi"]["dty"] + ".keti.re.kr", rr=False,
                       srv=[RELEASE], poa=list(poa), lbl=list(inventory.get("lbl", [])), et=et),
        "m2m:dvi": inventory["dvi"],
        "keti:cap": inventory["cap"]})


def refresh_request(device, rqi, et):
    """UPDATE <AE>: push the expiration time forward (heartbeat)."""
    return dict(op=UPDATE, to=CSE_ID + "/" + device, fr=device, rqi=rqi, rvi=RELEASE,
                pc={"m2m:ae": dict(et=et)})


def deregister_request(device, rqi):
    return dict(op=DELETE, to=CSE_ID + "/" + device, fr=device, rqi=rqi, rvi=RELEASE)


def response(rsc, rqi, pc=None, reason=None):
    out = dict(rsc=rsc, rqi=rqi, rvi=RELEASE)
    if pc is not None:
        out["pc"] = pc
    if reason:
        out["pc"] = {"m2m:dbg": reason}
    return out


def decode(raw):
    if len(raw) > MAX_MESSAGE:
        raise ValueError("message exceeds 64 KiB")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise ValueError("invalid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("message must be a JSON object")
    return value


def encode(message):
    return json.dumps(message, ensure_ascii=False, sort_keys=True).encode("utf-8")


def originator_of(topic, cse=CSE_ID):
    """(kind, device) for a request topic addressed to this CSE, else None."""
    parts = topic.split("/")
    if len(parts) == 6 and parts[0] == "" and parts[1] == "oneM2M" and parts[4] == cse and parts[5] == "json":
        if parts[2] in ("reg_req", "req") and ID.match(parts[3]):
            return parts[2], parts[3]
    return None


def _text(value, limit=200):
    return isinstance(value, str) and 0 < len(value) <= limit


def validate_registration(pc):
    """Returns (ae, dvi, cap) or raises ValueError naming the first bad field."""
    if not isinstance(pc, dict):
        raise ValueError("pc must be an object")
    ae, dvi, cap = pc.get("m2m:ae"), pc.get("m2m:dvi"), pc.get("keti:cap", {})
    if not isinstance(ae, dict) or not isinstance(dvi, dict) or not isinstance(cap, dict):
        raise ValueError("pc needs m2m:ae and m2m:dvi objects")
    if not isinstance(ae.get("rn"), str) or not ID.match(ae["rn"]):
        raise ValueError("m2m:ae.rn must be a safe lowercase ID")
    if not _text(ae.get("api")):
        raise ValueError("m2m:ae.api required")
    if type(ae.get("rr")) is not bool:
        raise ValueError("m2m:ae.rr must be a boolean")
    for field in ("srv", "poa", "lbl"):
        items = ae.get(field, [])
        if not isinstance(items, list) or len(items) > 32 or not all(_text(x) for x in items):
            raise ValueError("m2m:ae.%s must be a short list of strings" % field)
    parse_timestamp(ae.get("et"))
    for field in ("dlb", "man", "mod", "dty"):
        if not _text(dvi.get(field)):
            raise ValueError("m2m:dvi.%s required" % field)
    if dvi["dty"] not in DEVICE_TYPES:
        raise ValueError("m2m:dvi.dty must be one of " + ", ".join(DEVICE_TYPES))
    return ae, dvi, cap
