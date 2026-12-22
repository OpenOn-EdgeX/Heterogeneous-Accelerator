from datetime import datetime, timedelta, timezone
import json
import tempfile
import unittest

from m2m_discovery import protocol as P
from m2m_discovery.registry import Registry

T0 = datetime(2026, 11, 11, 6, 0, 0, tzinfo=timezone.utc)
FACTS = dict(dvi=dict(dlb="hw-aaaa", man="NGDSystems", mod="Newport", dty="csd", dvnm="node1"),
             cap=dict(arch="aarch64", cpu=dict(cores=4)), lbl=["dty:csd"])


def reg(device="csd-01", facts=FACTS, ttl=60, now=T0, rqi="r1"):
    return P.reg_req_topic(device), P.encode(P.register_request(device, rqi, facts, P.expiration(now, ttl)))


def req(message, device="csd-01"):
    return P.req_topic(device), P.encode(message)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.r = Registry(max_ttl=300)

    def one(self, topic, raw, now=T0):
        out = self.r.handle(topic, raw, now)
        self.assertEqual(len(out), 1)
        return out[0]

    def test_register_answers_on_the_devices_own_response_topic(self):
        topic, message = self.one(*reg())
        self.assertEqual(topic, P.reg_resp_topic("csd-01"))
        self.assertEqual(message["rsc"], P.RSC_CREATED)
        self.assertEqual(message["rqi"], "r1")
        self.assertEqual(message["pc"]["keti:link"]["dataTopic"], "m2m/images/csd-01")
        snap = self.r.snapshot(T0)
        self.assertEqual(snap["counts"], {"online": 1})
        self.assertEqual(snap["devices"][0]["dvi"]["dty"], "csd")
        self.assertEqual([e["event"] for e in snap["events"]], ["REGISTERED"])

    def test_body_claiming_another_sender_is_rejected(self):
        topic, raw = reg("csd-01")
        message = json.loads(raw); message["fr"] = "camera-07"
        _, reply = self.one(topic, P.encode(message))
        self.assertEqual(reply["rsc"], P.RSC_BAD_REQUEST)
        self.assertEqual(self.r.snapshot(T0)["devices"], [])

    def test_missing_device_info_is_rejected_with_reason(self):
        topic, raw = reg()
        message = json.loads(raw); del message["pc"]["m2m:dvi"]["dty"]
        _, reply = self.one(topic, P.encode(message))
        self.assertEqual(reply["rsc"], P.RSC_BAD_REQUEST)
        self.assertIn("dty", reply["pc"]["m2m:dbg"])

    def test_lifetime_is_capped_and_past_lifetime_refused(self):
        _, reply = self.one(*reg(ttl=99999))
        self.assertEqual(reply["pc"]["m2m:ae"]["et"], P.expiration(T0, 300))
        _, reply = self.one(*reg("cam-01", ttl=-5))
        self.assertEqual(reply["rsc"], P.RSC_BAD_REQUEST)

    def test_refresh_extends_and_expiry_needs_new_registration(self):
        self.one(*reg(ttl=60))
        later = T0 + timedelta(seconds=40)
        _, reply = self.one(*req(P.refresh_request("csd-01", "r2", P.expiration(later, 60))), later)
        self.assertEqual(reply["rsc"], P.RSC_UPDATED)
        self.assertEqual(self.r.snapshot(later + timedelta(seconds=50))["devices"][0]["state"], "online")
        gone = later + timedelta(seconds=61)
        self.assertEqual(self.r.expire(gone), ["csd-01"])
        self.assertEqual(self.r.expire(gone), [])          # logged once
        self.assertEqual(self.r.snapshot(gone)["devices"][0]["state"], "expired")
        self.assertFalse(self.r.is_accepting("csd-01", gone))
        _, reply = self.one(*req(P.refresh_request("csd-01", "r3", P.expiration(gone, 60))), gone)
        self.assertEqual(reply["rsc"], P.RSC_NOT_FOUND)

    def test_last_will_offline_then_reregistration_online(self):
        self.one(*reg())
        self.assertEqual(self.r.handle(P.presence_topic("csd-01"), b"offline", T0), [])
        self.assertEqual(self.r.snapshot(T0)["devices"][0]["state"], "offline")
        self.assertFalse(self.r.is_accepting("csd-01", T0))
        _, reply = self.one(*reg(rqi="r9"))
        self.assertEqual(reply["rsc"], P.RSC_CREATED)
        self.assertTrue(self.r.is_accepting("csd-01", T0))
        events = [e["event"] for e in self.r.snapshot(T0)["events"]]
        self.assertEqual(events, ["REGISTERED", "OFFLINE", "REREGISTERED"])

    def test_same_id_on_other_hardware_conflicts_until_old_one_is_gone(self):
        self.one(*reg())
        other = dict(FACTS, dvi=dict(FACTS["dvi"], dlb="hw-bbbb"))
        _, reply = self.one(*reg(facts=other))
        self.assertEqual(reply["rsc"], P.RSC_CONFLICT)
        self.assertEqual(self.r.snapshot(T0)["devices"][0]["dvi"]["dlb"], "hw-aaaa")
        later = T0 + timedelta(seconds=120)
        _, reply = self.one(*reg(facts=other, now=later), later)
        self.assertEqual(reply["rsc"], P.RSC_CREATED)      # old registration expired: ID may move

    def test_device_cannot_address_another_devices_resource(self):
        self.one(*reg())
        message = P.deregister_request("csd-01", "r4"); message["to"] = P.CSE_ID + "/gpu-host"
        _, reply = self.one(*req(message))
        self.assertEqual(reply["rsc"], P.RSC_NO_PRIVILEGE)

    def test_deregister_then_retrieve_not_found(self):
        self.one(*reg())
        _, reply = self.one(*req(P.deregister_request("csd-01", "r5")))
        self.assertEqual(reply["rsc"], P.RSC_DELETED)
        self.assertEqual(self.r.snapshot(T0)["devices"][0]["state"], "deregistered")
        _, reply = self.one(*req(dict(op=P.RETRIEVE, to=P.CSE_ID + "/csd-01", fr="csd-01", rqi="r6")))
        self.assertEqual(reply["rsc"], P.RSC_NOT_FOUND)
        # A late retained "online" must not revive a deleted registration.
        self.r.handle(P.presence_topic("csd-01"), b"online", T0)
        self.assertEqual(self.r.snapshot(T0)["devices"][0]["state"], "deregistered")

    def test_garbage_and_foreign_topics(self):
        _, reply = self.one(P.reg_req_topic("csd-01"), b"{not json")
        self.assertEqual(reply["rsc"], P.RSC_BAD_REQUEST)
        self.assertEqual(self.r.handle("/oneM2M/req/csd-01/other-cse/json", b"{}", T0), [])
        self.assertEqual(self.r.handle("m2m/images/csd-01", b"{}", T0), [])

    def test_state_survives_restart_with_presence_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            r = Registry(folder + "/state.json")
            r.handle(*reg(), now=T0); r.save()
            again = Registry(folder + "/state.json")
            snap = again.snapshot(T0)
            self.assertEqual(snap["devices"][0]["state"], "unknown")
            self.assertEqual(again.seq, 1)
            again.handle(P.presence_topic("csd-01"), b"online", T0)
            self.assertEqual(again.snapshot(T0)["devices"][0]["state"], "online")


if __name__ == "__main__":
    unittest.main()
