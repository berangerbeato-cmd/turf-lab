"""Readiness gate for the frozen daily operational research routine."""
import argparse
import hashlib
import json
import math
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from scripts.operational_topk import derive


PROTOCOL=Path("config/operational_daily_protocol.json")


def load_protocol():
    p=json.loads(PROTOCOL.read_text())
    if (p["version"]!="TURF_LAB_DAILY_V4_V5_1" or
        p["scope"]!="FRA_TROT_ATTELE_ONLY" or p["models"]!=["v4","v5"] or
        p["required_outputs"]!=["winner","top3","top4","top5"] or
        p["recommendations_allowed"] is not False):
        raise ValueError("Frozen daily operational contract changed")
    return p


def stamp(value):
    dt=datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None: raise ValueError("Timestamp must include timezone")
    return dt


def verify_topk(source,sidecar,require_prestart=True):
    """Independently verify all six unordered outputs against immutable scores."""
    load_protocol()
    source=Path(source); sidecar=Path(sidecar)
    raw=source.read_bytes()
    report=json.loads(raw)
    actual=json.loads(sidecar.read_text())
    expected=derive(source)
    for k in ("race_id","request_id","source","source_sha256","source_generated_at",
              "scheduled_start","research_only","recommendations_allowed","method"):
        if actual[k]!=expected[k]: raise ValueError("Top-k evidence mismatch: "+k)
    generated=stamp(report["generated_at"]); start=stamp(report["scheduled_start"])
    derived=stamp(actual["derived_at"])
    if not generated<start or derived<generated or (require_prestart and not derived<start):
        raise ValueError("Invalid source or Top-k derivation chronology")
    if set(actual["models"])!={"v4","v5"}:
        raise ValueError("Incomplete Top-k models")
    for model,key in (("v4","baseline"),("v5","v5")):
        pred=report["predictions"][key]
        probabilities=pred["p"]
        if (len(probabilities)!=len(report["numbers"]) or
            any(not math.isfinite(q) or not 0<=q<=1 for q in probabilities) or
            not math.isclose(sum(probabilities),1,rel_tol=0,abs_tol=1e-8)):
            raise ValueError("Invalid winner probabilities for "+model)
        a=actual["models"][model]; e=expected["models"][model]
        if set(a)!={"top3","top4","top5"}:
            raise ValueError("Incomplete outputs for "+model)
        for k in ("top3","top4","top5"):
            if a[k]["numbers"]!=e[k]["numbers"] or a[k]["search"]!=e[k]["search"]:
                raise ValueError("Top-k selection mismatch: "+model+" "+k)
            if not math.isclose(a[k]["joint_probability"],e[k]["joint_probability"],rel_tol=1e-12,abs_tol=1e-15):
                raise ValueError("Top-k probability mismatch: "+model+" "+k)
    return actual


class Regression(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source=Path(self.tmp.name)/"source.json"
        self.sidecar=Path(self.tmp.name)/"topk.json"
        model={"p":[1/6]*6,"stage":[[0]*6]*5,"top5":[1,2,3,4,5]}
        self.source.write_text(json.dumps({"race_id":"2099-01-01_R1C1","request_id":"test",
            "status":"PRESTART_RESEARCH_OUTSIDE_COHORT","recommendations_allowed":False,
            "numbers":[1,2,3,4,5,6],"predictions":{"baseline":model,"v5":model},
            "generated_at":"2000-01-01T10:00:00+00:00","scheduled_start":"2099-01-01T12:00:00+00:00"}))
        self.result=derive(self.source)
        self.sidecar.write_text(json.dumps(self.result))
    def test_complete(self):
        self.assertEqual(verify_topk(self.source,self.sidecar)["race_id"],"2099-01-01_R1C1")
    def test_missing_top4(self):
        del self.result["models"]["v5"]["top4"]
        self.sidecar.write_text(json.dumps(self.result))
        with self.assertRaises(ValueError): verify_topk(self.source,self.sidecar)
    def test_changed_probability(self):
        self.result["models"]["v4"]["top3"]["joint_probability"]=.9
        self.sidecar.write_text(json.dumps(self.result))
        with self.assertRaises(ValueError): verify_topk(self.source,self.sidecar)
    def test_wrong_digest(self):
        self.result["source_sha256"]="wrong"
        self.sidecar.write_text(json.dumps(self.result))
        with self.assertRaises(ValueError): verify_topk(self.source,self.sidecar)
    def test_late_derivation(self):
        self.result["derived_at"]="2099-01-01T12:01:00+00:00"
        self.sidecar.write_text(json.dumps(self.result))
        with self.assertRaises(ValueError): verify_topk(self.source,self.sidecar)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    if args.self_test: unittest.main(argv=["operational_routine"],exit=True)
    print(json.dumps(load_protocol()))


if __name__=="__main__": main()
