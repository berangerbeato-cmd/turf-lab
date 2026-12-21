"""Operational batch planning and history-scope validation, outside the cohort."""
import argparse
import hashlib
import json
import re
import tempfile
import unicodedata
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def verified_history(original, history, policy, day):
    raw_sha=digest(history)
    filtered=[r for r in history if r["date"]<day and r["date"][:7] not in policy["excluded_months"] and r["race_id"] not in policy["excluded_races"]]
    filtered_sha=digest(filtered)
    source_sha=original["history_sha256"]
    if source_sha==filtered_sha:
        scope="PROTOCOL_FILTERED"
    elif original.get("history_loader")=="scripts.predict_operational.load_history" and source_sha==raw_sha:
        if any(r["date"]>=day for r in history):
            raise ValueError("Non-prior operational history")
        scope="VERIFIED_OPERATIONAL_RAW_THEN_FROZEN_FILTER"
    else:
        raise ValueError("Prior history differs from original V4")
    return filtered,raw_sha,filtered_sha,source_sha,scope


def norm(s):
    return re.sub(r"[^A-Z0-9]","",unicodedata.normalize("NFKD",s.upper()).encode("ascii","ignore").decode())


def declared_recul(course):
    return re.search(r"\b(?:recul(?:er)?|rend(?:re)?)\s+(?:de\s+)?[1-9]\d*\s*m(?:etres?)?\b",
                 unicodedata.normalize("NFKD", course.get("conditions") or "").encode("ascii","ignore").decode(),
                 re.I) is not None


def distance_exclusion(course, participants):
    """Exclude the whole race, never trim the field to its first echelon."""
    if declared_recul(course):
        return "REND_DISTANCE"
    if not isinstance(participants, list) or len(participants) < 2:
        return "DISTANCE_UNVERIFIED"
    distances = set()
    for runner in participants:
        value = runner.get("handicapDistance") if isinstance(runner, dict) else None
        if not re.fullmatch(r"[1-9]\d*", str(value)):
            return "DISTANCE_UNVERIFIED"
        distances.add(int(value))
    if len(distances) > 1:
        return "REND_DISTANCE"
    if course.get("distance") and str(course["distance"]) != str(next(iter(distances))):
        return "DISTANCE_UNVERIFIED"
    return None


def plan(req, programme, now, store=None):
    day=req["date"]
    today=now.astimezone(ZoneInfo("Europe/Paris")).date()
    if not 0<=(date.fromisoformat(day)-today).days<=7:
        raise ValueError("Request date outside today to +7 days")
    venues=req.get("venues",[])
    ids=req.get("races",[])
    if not isinstance(venues,list) or not isinstance(ids,list):
        raise ValueError("venues and races must be lists")
    if venues and ids:
        raise ValueError("Supply venues or races, not both")
    if any(not isinstance(v,str) for v in venues) or any(not isinstance(r,str) for r in ids):
        raise ValueError("Venue names and race IDs must be strings")
    # Empty selection means all French meetings in the existing eligible scope.
    # An explicit wildcard is equivalent; do not silently broaden invalid names.
    if len(venues)==1 and venues[0].strip().upper() in ("*","ALL","TOUS"):
        venues=[]
    requested={norm(v) for v in venues}
    if venues and (len(requested)!=len(venues) or "" in requested):
        raise ValueError("Invalid or duplicate venue")
    wanted=set(ids)
    if ids and (len(wanted)!=len(ids) or any(not re.fullmatch(r"R[1-9][0-9]?C[1-9][0-9]?",s) for s in ids)):
        raise ValueError("Invalid or duplicate race IDs")
    meetings=programme.get("programme",programme).get("reunions",[])
    found=set(); found_ids=set(); selected=[]; skipped=[]
    for m in meetings:
        if m.get("pays",{}).get("code")!="FRA": continue
        hip=m.get("hippodrome",{})
        names={norm(hip.get(k) or "") for k in ("libelleCourt","libelleLong","code")}
        matches=names & requested
        if venues and not matches: continue
        found.update(matches)
        for c in m.get("courses",[]):
            rn,cn=m["numOfficiel"],c["numOrdre"]
            rid=f"R{rn}C{cn}"
            if ids and rid not in wanted: continue
            found_ids.add(rid)
            start=datetime.fromtimestamp(c["heureDepart"]/1000,timezone.utc)
            reason=None
            if c.get("discipline") not in ("ATTELE","TROT_ATTELE"): reason="OUTSIDE_HARNESS_SCOPE"
            elif c.get("statut")=="COURSE_ANNULEE": reason="CANCELLED"
            elif start<=now or c.get("ordreArrivee") or c.get("arriveeDefinitive"): reason="ALREADY_STARTED"
            elif declared_recul(c):
                reason = "REND_DISTANCE"
            elif store is not None:
                raw = store.race(day, rn, cn, "participants")
                reason = distance_exclusion(c, raw.get("participants") if isinstance(raw, dict) else None)
            elif c.get("participants"):
                reason = distance_exclusion(c, c["participants"])
            row={"date":day,"reunion":rn,"course":cn,"race":rid,"venue":hip.get("libelleCourt"),"scheduled_start":start.isoformat()}
            if reason: skipped.append(dict(row,reason=reason))
            else: selected.append(row)
    if requested-found or wanted-found_ids:
        available=sorted({m.get("hippodrome",{}).get("libelleCourt") or m.get("hippodrome",{}).get("code") or "(unknown)" for m in meetings if m.get("pays",{}).get("code")=="FRA"})
        raise ValueError("Unknown meeting or race: "+str(sorted((requested-found)|(wanted-found_ids)))+"; available French venues: "+", ".join(available))
    selected.sort(key=lambda r:r["scheduled_start"])
    if (not selected and (venues or ids)) or len(selected)>256 or len({r["race"] for r in selected})!=len(selected):
        raise ValueError("No eligible explicitly requested races, duplicate IDs, or more than 256 eligible races")
    return {"include":selected,"skipped":skipped}


class Regression(unittest.TestCase):
    def test_distance(self):
        def field(*values):
            return [{"handicapDistance": v} for v in values]
        self.assertIsNone(distance_exclusion({"conditions":"Autostart"}, field(2150,"2150")))
        for other in (2900, 2925, 2915):
            self.assertEqual(distance_exclusion({}, field(2875,other)), "REND_DISTANCE")
        self.assertEqual(distance_exclusion({"conditions":"Recul de 25 m."}, None), "REND_DISTANCE")
        self.assertEqual(distance_exclusion({}, field(2875,None)), "DISTANCE_UNVERIFIED")

    def test_history_scopes(self):
        h=[{"date":"2024-11-02","race_id":"a"},{"date":"2026-12-03","race_id":"b"}]
        policy={"excluded_months":{"2024-11":""},"excluded_races":{}}
        filtered=[h[1]]
        for original,scope in [({"history_sha256":digest(filtered)},"PROTOCOL_FILTERED"),({"history_sha256":digest(h),"history_loader":"scripts.predict_operational.load_history"},"VERIFIED_OPERATIONAL_RAW_THEN_FROZEN_FILTER")]:
            result=verified_history(original,h,policy,"2026-12-04")
            self.assertEqual(result[0],filtered)
            self.assertEqual(result[-1],scope)
        for original in [{"history_sha256":"bad"},{"history_sha256":digest(h)}]:
            with self.assertRaises(ValueError): verified_history(original,h,policy,"2026-12-04")
    def test_future_history_rejected(self):
        h=[{"date":"2026-12-04","race_id":"a"}]
        with self.assertRaises(ValueError):
            verified_history({"history_sha256":digest(h),"history_loader":"scripts.predict_operational.load_history"},h,{"excluded_months":{},"excluded_races":{}},"2026-12-04")
    def test_programme(self):
        now=datetime(2026,12,4,8,tzinfo=timezone.utc)
        ms=int(now.timestamp()*1000)+3600000
        meeting={"pays":{"code":"FRA"},"hippodrome":{"libelleCourt":"SAINT BRIEUC"},"numOfficiel":3,"courses":[{"numOrdre":1,"discipline":"ATTELE","heureDepart":ms},{"numOrdre":2,"discipline":"MONTE","heureDepart":ms},{"numOrdre":3,"discipline":"ATTELE","heureDepart":ms-7200000}]}
        p={"programme":{"reunions":[meeting]}}
        result=plan({"date":"2026-12-04","venues":["Saint-Brieuc"]},p,now)
        self.assertEqual([x["race"] for x in result["include"]],["R3C1"])
        self.assertEqual([x["reason"] for x in result["skipped"]],["OUTSIDE_HARNESS_SCOPE","ALREADY_STARTED"])
        with self.assertRaises(ValueError): plan({"date":"2026-12-04","venues":["Vincennes"]},p,now)

    def test_all_venues(self):
        now=datetime(2026,12,4,8,tzinfo=timezone.utc)
        ms=int(now.timestamp()*1000)+3600000
        def meeting(n,country,name):
            return {"pays":{"code":country},"hippodrome":{"libelleCourt":name},"numOfficiel":n,
                    "courses":[{"numOrdre":1,"discipline":"ATTELE","heureDepart":ms},
                               {"numOrdre":2,"discipline":"MONTE","heureDepart":ms},
                               {"numOrdre":3,"discipline":"ATTELE","heureDepart":ms,"statut":"COURSE_ANNULEE"},
                               {"numOrdre":4,"discipline":"ATTELE","heureDepart":ms-7200000}]}
        p={"programme":{"reunions":[meeting(1,"FRA","PARIS-VINCENNES"),meeting(2,"FRA","LYON"),meeting(3,"BEL","MONS")]}}
        for selector in ({},{"venues":[]},{"venues":["*"]},{"venues":["ALL"]},{"venues":["TOUS"]}):
            with self.subTest(selector=selector):
                result=plan({"date":"2026-12-04",**selector},p,now)
                self.assertEqual([x["race"] for x in result["include"]],["R1C1","R2C1"])
                self.assertEqual(len(result["skipped"]),6)
        for selector in ({"venues":["*","LYON"]},{"venues":["LYON"],"races":["R1C1"]},{"venues":"*"},{"venues":[""]},{"venues":["UNKNOWN"]}):
            with self.subTest(selector=selector):
                with self.assertRaises(ValueError): plan({"date":"2026-12-04",**selector},p,now)
        self.assertEqual([x["race"] for x in plan({"date":"2026-12-04","races":["R2C1"]},p,now)["include"]],["R2C1"])

    def test_large_and_empty_daily_programme(self):
        now=datetime(2026,12,4,8,tzinfo=timezone.utc)
        ms=int(now.timestamp()*1000)+3600000
        meetings=[{"pays":{"code":"FRA"},"hippodrome":{"libelleCourt":str(n)},"numOfficiel":n,
                   "courses":[{"numOrdre":i,"discipline":"ATTELE","heureDepart":ms} for i in range(1,11)]}
                  for n in range(1,6)]
        self.assertEqual(len(plan({"date":"2026-12-04"},{"reunions":meetings},now)["include"]),50)
        self.assertEqual(plan({"date":"2026-12-04"},{"reunions":[]},now)["include"],[])


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    parser.add_argument("--request")
    parser.add_argument("--output")
    args=parser.parse_args()
    if args.self_test:
        unittest.main(argv=["daily_preparation_plan"],exit=True)
    from turf_lab.evidence import EvidenceStore
    req=json.loads(Path(args.request).read_text())
    with tempfile.TemporaryDirectory() as tmp:
        store = EvidenceStore(Path(tmp), max_requests=257)
        programme = store.programme(req["date"])
        if not programme: raise ValueError("PMU programme unavailable")
        result = plan(req, programme, datetime.now(timezone.utc), store)
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False))


if __name__=="__main__": main()
