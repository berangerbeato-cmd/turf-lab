"""Independent seasonal audit. Read-only archive input; outputs only research folder."""
import argparse
import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from turf_lab.history_sync import History, read_gzip
from turf_lab.month_history import identity

OUT=Path("research/seasonality/results.json")
SEASONS=("winter","spring","summer","autumn")
def season(day):
    m=int(day[5:7])
    return SEASONS[(m%12)//3]
def dq(p):
    i=str(p.get("incident") or "")
    return i.startswith("DISQUALIFIE") or i=="DISTANCE"
def rank(p):
    r=p.get("ordreArrivee")
    return r if isinstance(r,int) and not isinstance(r,bool) and r>0 and not dq(p) else None
def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def contrast(groups, metric, a, b):
    # Equal weight per horse; each matched stratum has same horse/year/age/venue/start/distance band/class.
    # Horses with multiple matched strata do not dominate. Cluster bootstrap by horse.
    matched=defaultdict(list)
    strata=0
    for k,s in groups.items():
        if len(s[a][metric])>=2 and len(s[b][metric])>=2:
            matched[k[0]].append(mean(s[b][metric])-mean(s[a][metric]))
            strata+=1
    values=[mean(v) for v in matched.values()]
    if not values: return {"horses":0,"strata":0,"delta":None,"ci95":None}
    rng=random.Random(20261205)
    if len(values)>=30:
        boot=sorted(mean(rng.choices(values,k=len(values))) for _ in range(400))
        ci=[boot[10],boot[389]]
    else: ci=None
    return {"horses":len(values),"strata":strata,"delta":mean(values),"ci95":ci}
def summarize(records):
    archive=Counter(); excluded=Counter(); overall=defaultdict(lambda:defaultdict(list))
    groups=defaultdict(lambda:defaultdict(lambda:defaultdict(list)))
    horse_seasons=defaultdict(Counter)
    weather_keys=Counter()
    for r in records:
        day=r["date"]; yr=day[:4]; s=season(day)
        archive[(yr,s)]+=1
        ps=[p for p in r["participants"] if p.get("statut")=="PARTANT"]
        if len(ps)<2: excluded["field_too_small"]+=1;continue
        ranks=[rank(p) for p in ps if rank(p) is not None]
        if len(ranks)<2: excluded["too_few_classified"]+=1;continue
        course=r.get("course") or {}
        for k,v in course.items():
            if v is not None and any(t in k.lower() for t in ("meteo","weather","temperature","humid","wind","vent","terrain","piste")):weather_keys[k]+=1
        import re
        match=re.search(r"Course\s+([A-G])\b",str(course.get("conditions") or ""),re.I)
        cl=match.group(1).upper() if match else "UNKNOWN"
        for p in ps:
            try: hid=identity(p)
            except ValueError: excluded["missing_identity"]+=1;continue
            if not r.get("venue") or not r.get("distance_m") or not r.get("start_type"):excluded["missing_context"]+=1;continue
            if not p.get("age"):excluded["missing_age"]+=1;continue
            k=(hid,yr,p["age"],r["venue"],r["start_type"],int(r["distance_m"])//200,cl)
            horse_seasons[hid][s]+=1
            vals={"dq":float(dq(p))}
            q=rank(p)
            if q is not None:
                # Fraction of classified opponents beaten (ties count half); excludes unclassified.
                vals["relative_rank"]=sum((q<x)+.5*(q==x) for x in ranks if x!=q)/(len(ranks)-1) if ranks.count(q)==1 else (sum((q<x)+.5*(q==x) for x in ranks)-.5)/(len(ranks)-1)
            for m,v in vals.items():
                overall[(yr,s)][m].append(v); groups[k][s][m].append(v)
    by_year={y:{s:{"races":archive[(y,s)],**{m:{"n":len(v),"mean":mean(v)} for m,v in overall[(y,s)].items() if v}} for s in SEASONS} for y in sorted({y for y,s in archive})}
    comparisons={}
    for label,years in (("2022_2024",{"2022","2023","2024"}),("2025",{"2025"}),("2026_partial",{"2026"})):
        cohort={k:v for k,v in groups.items() if k[1] in years}
        comparisons[label]={f"{a}_to_{b}":{m:contrast(cohort,m,a,b) for m in ("dq","relative_rank")} for a,b in (("winter","summer"),("winter","spring"),("summer","autumn"))}
    return {"status":"EXPLORATORY_RESEARCH_ONLY","by_year":by_year,"matched_comparisons":comparisons,
            "horses":len(horse_seasons),"matched_context_strata":len(groups),"excluded":dict(excluded),"weather_fields_present":dict(weather_keys),
            "limitations":["Calendar seasons are proxies, not actual observed temperature/humidity.",
            "Matched groups are selected for repeated attendance, potentially biased; no causal inference.",
            "Age, venue, year, start type, class, 200m distance band controlled by exact matching; no control for changing fitness/opposition or trainer decisions.",
            "2026 incomplete; 2025/2026 already inspected in other studies; not an independent validation.",
            "No V5 run, model change, predictions, odds or betting outputs."]}
def main():
    policy=json.loads(Path("config/full_history_protocol.json").read_text())
    hist=History()
    ids=[]; manifest=[]; exclusions=Counter()
    def records():
        for rid,meta in sorted(hist.entries.items()):
            day=rid[:10]
            if not "2022-01-01"<=day<="2026-09-30":continue
            if day[:7] in policy["excluded_months"] or rid in policy["excluded_races"]:
                exclusions["policy_exclusion"]+=1;continue
            r=read_gzip(meta["file"],meta["sha256"])
            if r["race_id"]!=rid or r["date"]!=day or r.get("country")!="FRA":raise ValueError("Archive mismatch "+rid)
            ids.append(rid);manifest.append((rid,meta["sha256"]))
            yield r
    result=summarize(records())
    if not ids:raise ValueError("No archives found")
    result.update(source_races=len(ids),source_manifest_sha256=digest(manifest),source_exclusions=dict(exclusions),source_range=[ids[0][:10],ids[-1][:10]])
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(OUT.read_text())
def self_test():
    assert [season(f"2025-{m:02d}-01") for m in (1,3,6,9,12)]==["winter","spring","summer","autumn","winter"]
    p={"statut":"PARTANT","ordreArrivee":1,"incident":"DISQUALIFIE"}
    assert dq(p) and rank(p) is None
    assert contrast({},"dq","winter","summer")["delta"] is None
if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--self-test",action="store_true");a=parser.parse_args()
    if a.self_test:self_test()
    else:main()
