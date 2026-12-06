"""Aggregate retrospective audit of observed activity trajectories and incident rates."""
import argparse
import json
import math
from collections import Counter, defaultdict, deque
from datetime import date
from pathlib import Path
from statistics import mean, stdev
from research.seasonality.audit import dq, digest
from research.seasonality.phase2 import PERIODS
from research.seasonality.activity import band, GAP_BANDS
from turf_lab.history_sync import History, read_gzip
from turf_lab.month_history import identity

OUT=Path("research/seasonality/trajectory_results.json")
MIN_HORSES=30
def trend(recent,prior):
    return "increasing" if recent>prior else "decreasing" if recent<prior else "stable"
def aggregate(records,excluded_months):
    first=date(2022,1,1)
    fences=[first]
    for m in excluded_months:
        d=date.fromisoformat(m+"-01")
        fences.append(date(d.year+(d.month==12),1 if d.month==12 else d.month+1,1))
    history={}; counts=Counter(); stats=defaultdict(lambda:[0,0])
    groups=defaultdict(lambda:defaultdict(lambda:[0,0]))
    active_segment=first
    for day,rows in records:
        segment=max(f for f in fences if f<=day)
        if segment!=active_segment:history.clear();active_segment=segment
        today=Counter()
        y=str(day.year)
        period=next((p for p,ys in PERIODS.items() if y in ys),None)
        for r in rows:
            counts["races"]+=1
            for p in r["participants"]:
                if p.get("statut")!="PARTANT":continue
                counts["starts"]+=1
                try:h=identity(p);age=int(p.get("age") or 0)
                except (ValueError,TypeError):continue
                if age<1:continue
                prev,dates=history.get(h,(None,deque()))
                while dates and (day-dates[0]).days>90:dates.popleft()
                today[h]+=1
                if (day-segment).days<90:
                    counts["warmup_excluded"]+=1;continue
                if prev is None:
                    counts["no_previous_observed_start"]+=1;continue
                recent=sum((day-old).days<=30 for old in dates)
                prior=sum(30<(day-old).days<=60 for old in dates)
                t=trend(recent,prior);d=int(dq(p));counts["eligible"]+=1
                gap=band((day-prev).days,GAP_BANDS)
                # Report collective observed trajectories; never emit horse IDs.
                for per in ("all",period):
                    row=stats[(per,t)];row[0]+=1;row[1]+=d
                # Match the same horse/year/age and observed recent count, gap band,
                # start type and distance band. Compare only represented trajectories.
                if r.get("start_type") and r.get("distance_m"):
                    k=(h,y,age,recent,gap,r["start_type"],int(r["distance_m"])//400)
                    a=groups[k][t];a[0]+=1;a[1]+=d
        for h,n in today.items():
            _,dates=history.get(h,(None,deque()))
            dates.extend([day]*n);history[h]=(day,dates)
    results={}
    for (per,t),(n,k) in sorted(stats.items()):
        results.setdefault(per,{})[t]={"starts":n,"incidents":k,"fraction":k/n}
    matched={}
    for period,years in PERIODS.items():
        hvals=defaultdict(list);strata=0
        for k,ss in groups.items():
            if k[1] not in years or "increasing" not in ss or "decreasing" not in ss:continue
            a,b=ss["increasing"],ss["decreasing"]
            if min(a[0],b[0])<1:continue
            hvals[k[0]].append(b[1]/b[0]-a[1]/a[0]);strata+=1
        xs=[mean(v) for v in hvals.values()];n=len(xs)
        m=mean(xs) if n>=MIN_HORSES else None
        se=stdev(xs)/math.sqrt(n) if n>=MIN_HORSES else None
        matched[period]={"horses":n,"strata":strata,"difference":m,
          "approx_ci95":[m-1.96*se,m+1.96*se] if se is not None else None}
    return {"status":"EXPLORATORY_DESCRIPTIVE_ONLY","counts":dict(counts),"aggregate":results,"matched":matched,
     "limitations":["Trajectory compares preceding 1–30 and 31–60 calendar days, not physiological workload, and excludes current day.",
       "Known excluded months reset histories; first 90 days of each segment are not eligible.",
       "Matched differences are decreasing minus increasing activity; same horse/year/age, recent count, gap band, start type and distance band. Equal horse weighting.",
       "DQ is an observed incident, not a medical diagnosis. Trainer choice, unobserved racing/training and selection remain confounders.",
       "Approximate horse-level intervals are exploratory, not causal or predictive validation.",
       "No weather, horse-level output, odds, predictive model, or production changes."]}
def main():
    policy=json.loads(Path("config/full_history_protocol.json").read_text())
    hist=History();manifest=[];excluded=Counter()
    def records():
        current=None;batch=[]
        for rid,meta in sorted(hist.entries.items()):
            day=rid[:10]
            if not "2022-01-01"<=day<="2026-09-30":continue
            if day[:7] in policy["excluded_months"] or rid in policy["excluded_races"]:
                excluded["policy_exclusion"]+=1;continue
            r=read_gzip(meta["file"],meta["sha256"])
            if r["race_id"]!=rid or r["date"]!=day or r.get("country")!="FRA":raise ValueError("Archive mismatch "+rid)
            manifest.append((rid,meta["sha256"]))
            if current is not None and day!=current:
                yield date.fromisoformat(current),batch;batch=[]
            current=day;batch.append(r)
        if batch:yield date.fromisoformat(current),batch
    result=aggregate(records(),policy["excluded_months"])
    if not manifest:raise ValueError("No archive records")
    result.update(source_races=len(manifest),source_range=[manifest[0][0][:10],manifest[-1][0][:10]],
      source_manifest_sha256=digest(manifest),source_exclusions=dict(excluded))
    OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps(result["counts"],indent=2))
def self_test():
    assert [trend(1,2),trend(2,1),trend(0,0)]==["decreasing","increasing","stable"]
    assert aggregate([],{"2024-11":"missing"})["aggregate"]=={}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true")
    if p.parse_args().self_test:self_test()
    else:main()
