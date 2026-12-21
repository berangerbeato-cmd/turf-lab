"""Rebuild the frozen historical feature specifications, filter target races only."""
import gzip, json, hashlib, pickle
from pathlib import Path
from itertools import groupby
from collections import Counter
from scripts.daily_preparation_plan import distance_exclusion
from scripts.train_available_history_v3 import sources
from scripts.train_v4_full import read, sha, save
from scripts.full50_prospective import scalar, history_stats, identity
from turf_lab.available_history_research import available_features, variant
from turf_lab.full_history_evaluation import chronological
from turf_lab.v4_retrain_data import reconcile, load_paired_cohort, v4_rows
from turf_lab.v4_speed_data import raw_pace_records, dated_speed_features, append_speed
from turf_lab.v4_multi_features import bring_historical_money, derive, attach
from turf_lab.ranking_research import finish
from turf_lab.v4_next_research import dq_label

OUT = Path("equal_distance")

def build():
    OUT.mkdir(exist_ok=True)
    split = {}
    manifest = read("reports/full_history/datasets/manifest.json")
    for name, meta in manifest["splits"].items():
        print(name, meta["file"])
        assert sha(meta["file"]) == meta["sha256"]
        with gzip.open(meta["file"], "rt") as f:
            split[name] = [json.loads(line) for line in f]
        assert len(split[name]) == meta["races"]
    chronological(split["train"], split["validation"], split["test"])
    frames = sum(split.values(), [])
    assert len({r["race_id"] for r in frames}) == len(frames)
    del split
    records, hashes = sources()
    print("Source races", len(records))
    # Read individual distances and the three Full50 inputs from verified partitions.
    selected = {r["race_id"] for r in records}
    raw = {}
    for path in sorted(Path("data").glob("month_*/manifest.json")):
        for meta in read(path)["partitions"]:
            rid = meta["race_id"]
            if rid not in selected:
                continue
            b = gzip.decompress(Path(meta["file"]).read_bytes())
            assert hashlib.sha256(b).hexdigest() == meta["sha256"]
            r = json.loads(b)
            assert rid == r["race_id"] and rid not in raw
            keys = "numPmu nom nomMere nomPere idCheval statut incident ordreArrivee handicapDistance proprietaire avisEntraineur entraineur".split()
            raw[rid] = dict(date=r["date"],course={k:r["course"].get(k) for k in ("conditions","montantPrix","distance")},
                            participants=[{k:p.get(k) for k in keys} for p in r["participants"]])
            raw[rid]["course"]["distance"] = r["distance_m"]
    assert raw.keys() == selected
    audit = Counter()
    keep = set()
    truth, dq = {}, {}
    for row in frames:
        rid = row["race_id"]
        r = raw[rid]
        reason = distance_exclusion(r["course"], r["participants"])
        audit[reason or "eligible"] += 1
        if not reason:
            keep.add(rid)
            truth[rid] = finish(r["participants"])
            dq[rid] = {p["numPmu"]:dq_label(p) for p in r["participants"]}
    print("Distance filter", audit)
    save(OUT/"scope.json", dict(counts=dict(audit), sources=hashes, last=max(r["date"] for r in frames),
                               targets=sorted(keep), policy="All earlier starts retained as historical predictors only"))
    assert keep and audit["REND_DISTANCE"] > 0
    frames = [r for r in frames if r["race_id"] in keep]
    historic, _ = available_features(records, frames, read("config/v4_full_training.json")["dq_prior_strength"])
    del frames
    v3 = variant(historic,"last5_available_dq20")
    pairs, allowed, _ = load_paired_cohort()
    patched, _, _ = reconcile(historic,pairs,allowed)
    orig = v4_rows(patched)
    del historic, pairs, patched
    print("Rebuilding speed and form")
    speed, _ = dated_speed_features(raw_pace_records(records),read("config/speed_v7_protocol.json"))
    base, _ = append_speed(orig,speed)
    del orig, speed
    aux, _ = derive(base,bring_historical_money(records))
    rows, _ = attach(base,aux)
    del aux, base, records
    by = {r["race_id"]:r for r in rows}
    assert by.keys() == keep
    stats = history_stats([])
    for day, group in groupby(sorted(raw.items(),key=lambda x:x[1]["date"]),key=lambda x:x[1]["date"]):
        batch = list(group)
        for rid, target in batch:
            if rid not in keep:
                continue
            ps = {p["numPmu"]:p for p in target["participants"]}
            for h in by[rid]["runners"]:
                p = ps[h["number"]]
                assert identity(p) == h["horse_id"] and len(h["features"]) == 47
                h["features"] = list(h["features"]) + scalar(p,target,stats)
        # Same-day results cannot contribute to features for this day.
        for table, delta in zip(stats,history_stats([r for _,r in batch])):
            for key,(total,n) in delta.items():
                table[key][0] += total
                table[key][1] += n
    assert {r["race_id"] for r in v3} == keep
    with open("equal_frames.pkl","wb") as f:
        pickle.dump((v3,rows,truth,dq),f,protocol=5)
    print("Verified",len(keep),"equal-distance races")

if __name__ == "__main__":
    build()
