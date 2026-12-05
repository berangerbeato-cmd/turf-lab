"""Retrospective animal-welfare audit of observed competition activity and disqualifications."""
import argparse
import json
from collections import Counter, defaultdict, deque
from datetime import date
from pathlib import Path
from statistics import mean
from research.seasonality.audit import dq, digest
from research.seasonality.phase2 import PERIODS
from research.seasonality.phase3 import age_group
from turf_lab.history_sync import History, read_gzip
from turf_lab.month_history import identity

OUT=Path("research/seasonality/activity_results.json")
WINDOWS=(30,60,90)
GAP_BANDS=((7,"01–07"),(14,"08–14"),(30,"15–30"),(60,"31–60"),(90,"61–90"),(float("inf"),"91+"))
COUNT_BANDS=((0,"0"),(1,"1"),(2,"2"),(4,"3–4"),(6,"5–6"),(float("inf"),"7+"))

def band(value,bands):
    return next(label for maximum,label in bands if value<=maximum)

def add(stats,key,dq_value):
    row=stats[key]
    row[0]+=1;row[1]+=int(dq_value)

def run(records, excluded_months):
    # Clear histories through known archive holes. Same-day events cannot be
    # counted as prior starts. No inferred training or medical history.
    first=date(2022,1,1)
    reset_dates=sorted(date.fromisoformat(m+"-01") for m in excluded_months)
    fences=[]
    for day in reset_dates:
        y,m=day.year,day.month
        fences.append(date(y+(m==12),1 if m==12 else m+1,1))
    history={}
    stats=defaultdict(lambda:[0,0])
    counts=Counter(); age_counts=Counter()
    last_segment=first
    for day,rows in records:
        segment=max([first]+[f for f in fences if f<=day])
        if segment!=last_segment:
            history.clear(); last_segment=segment
        today=defaultdict(int)
        for r in rows:
            counts["races"]+=1
            period=next((name for name,years in PERIODS.items() if str(day.year) in years),None)
            for p in r["participants"]:
                if p.get("statut")!="PARTANT":continue
                counts["starts_seen"]+=1
                try:h=identity(p);age=int(p.get("age") or 0)
                except (ValueError,TypeError):continue
                if age<=0:continue
                age_counts[age_group(age)]+=1
                d=dq(p)
                prev,dates=history.get(h,(None,deque()))
                while dates and (day-dates[0]).days>90:dates.popleft()
                today[h]+=1
                if (day-segment).days<90:
                    counts["excluded_warmup"]+=1;continue
                counts["window_eligible"]+=1
                cats=("all",age_group(age))
                periods=("all",period)
                for per in periods:
                    for a in cats:
                        if prev is not None:
                            gap=(day-prev).days
                            if gap>0:add(stats,("observed_gap",per,a,band(gap,GAP_BANDS)),d)
                        for w in WINDOWS:
                            n=sum((day-old).days<=w for old in dates)
                            add(stats,(f"prior_{w}d",per,a,band(n,COUNT_BANDS)),d)
                if prev is None:counts["no_previous_observed_start"]+=1
                else:counts["gap_eligible"]+=1
        for h,n in today.items():
            _,dates=history.get(h,(None,deque()))
            dates.extend([day]*n);history[h]=(day,dates)
    result={}
    for (measure,period,age,group),(n,d) in sorted(stats.items()):
        result.setdefault(measure,{}).setdefault(period,{}).setdefault(age,{})[group]={
            "starts":n,"disqualifications":d,"observed_dq_fraction":d/n}
    return {"status":"EXPLORATORY_WELFARE_DESCRIPTIVE_ONLY","counts":dict(counts),
            "age_counts":dict(age_counts),"results":result,
            "limitations":["Recorded French harness starts only, not true training or rest. Disqualification is an observed race incident, not a medical diagnosis.",
              "Known missing months reset histories; 90 days of observations required after dataset start or reset. Other missing races or starts outside this archive can still bias counts.",
              "The first observed participation per horse per segment has no measurable preceding interval.",
              "Counts exclude the current date. Rates are unadjusted observed fractions, not causal or individual estimates. Repeat starts are dependent; no formal significance claim.",
              "2026 ends September 30. No weather, odds, forecasts, horse-level output or model changes."]}

def main():
    policy=json.loads(Path("config/full_history_protocol.json").read_text())
    hist=History();manifest=[];excluded=Counter()
    def days():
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
                yield date.fromisoformat(current),batch
                batch=[]
            current=day;batch.append(r)
        if batch:yield date.fromisoformat(current),batch
    output=run(days(),policy["excluded_months"])
    if not manifest:raise ValueError("No archive records")
    output.update(source_races=len(manifest),source_range=[manifest[0][0][:10],manifest[-1][0][:10]],
                  source_manifest_sha256=digest(manifest),source_exclusions=dict(excluded))
    OUT.write_text(json.dumps(output,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps(output["counts"],indent=2))

def self_test():
    assert band(7,GAP_BANDS)=="01–07" and band(8,GAP_BANDS)=="08–14"
    assert band(0,COUNT_BANDS)=="0" and band(7,COUNT_BANDS)=="7+"
    assert run([],{"2024-11":"missing"})["results"]=={}

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true")
    if p.parse_args().self_test:self_test()
    else:main()
