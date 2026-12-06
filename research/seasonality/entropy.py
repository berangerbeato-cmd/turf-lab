"""Descriptive entropy and rhythm changes in observed competition histories."""
import argparse
import json
import math
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import mean, median
from research.seasonality.audit import dq, digest
from research.seasonality.activity import band, GAP_BANDS
from research.seasonality.phase3 import age_group
from turf_lab.history_sync import History, read_gzip
from turf_lab.month_history import identity

OUT=Path("research/seasonality/entropy_results.json")
BLOCK=8

def entropy(values,levels):
    c=Counter(values);n=len(values)
    return -sum((v/n)*math.log(v/n) for v in c.values())/math.log(levels) if n else 0.
def level(e):
    return "low" if e<1/3 else "medium" if e<2/3 else "high"
def switches(values):
    return sum(a!=b for a,b in zip(values,values[1:]))/(len(values)-1) if len(values)>1 else 0.
def change(a,b):
    # Predefined descriptive rule; not a medical or predictive threshold.
    return abs(a-b)>=7 and max(a,b)>=2*min(a,b)
def stats(xs):
    return {"blocks":len(xs),"mean_entropy":mean(x[0] for x in xs),
        "mean_gap_switch_fraction":mean(x[1] for x in xs),
        "median_gap_days":median(x[2] for x in xs),
        "mean_incident_sequence_entropy":mean(x[3] for x in xs)}
def audit(records,excluded_months):
    first=date(2022,1,1);fences=[first]
    for m in excluded_months:
        d=date.fromisoformat(m+"-01")
        fences.append(date(d.year+(d.month==12),1 if d.month==12 else d.month+1,1))
    active=first;history={};counts=Counter();by_group=defaultdict(list)
    transitions=Counter();rhythm_changes=Counter();incidents=Counter()
    for day,rows in records:
        segment=max(f for f in fences if f<=day)
        if segment!=active:
            history.clear();active=segment
        today={}
        for r in rows:
            counts["races"]+=1
            for p in r["participants"]:
                if p.get("statut")!="PARTANT":continue
                counts["starts"]+=1
                try:h=identity(p);age=int(p.get("age") or 0)
                except (ValueError,TypeError):continue
                if age<1:continue
                if h in today:counts["duplicate_horse_days"]+=1
                prev=today.get(h)
                today[h]=(age,max(int(dq(p)),prev[1] if prev else 0))
        for h,(age,d) in today.items():
            state=history.get(h)
            if state is None:
                history[h]={"last":day,"gaps":[],"dq":[],"old":None,"old_change":None};continue
            gap=(day-state["last"]).days
            if gap<=0:raise ValueError("Nonchronological history")
            state["last"]=day;state["gaps"].append(gap);state["dq"].append(d)
            if len(state["gaps"])<BLOCK:continue
            gs=state["gaps"];ds=state["dq"]
            labels=[band(g,GAP_BANDS) for g in gs]
            e=entropy(labels,6);l=level(e);med=median(gs)
            x=(e,switches(labels),med,entropy(ds,2))
            for key in ("all","age:"+age_group(age),"year:"+str(day.year)):
                by_group[key].append(x)
            counts["blocks"]+=1
            counts["entropy_"+l]+=1
            # Same observed block only, no relation to a future outcome.
            incidents["adjacent_pairs"]+=len(ds)-1
            incidents["same_outcome_pairs"]+=sum(a==b for a,b in zip(ds,ds[1:]))
            incidents["adjacent_double_incidents"]+=sum(a==b==1 for a,b in zip(ds,ds[1:]))
            old=state["old"]
            if old is not None:
                old_level,old_med=old
                transitions[(old_level,l)]+=1
                rhythm_changes["adjacent_blocks"]+=1
                large=change(old_med,med)
                if large:
                    rhythm_changes["large_changes"]+=1
                    rhythm_changes["toward_longer" if med>old_med else "toward_shorter"]+=1
                if state["old_change"] is not None:
                    before,after=state["old_change"]
                    rhythm_changes["changes_with_followup"]+=1
                    # Persistence: following block remains on same side of original median,
                    # with at least half of the initial absolute difference retained.
                    persisted=(med-before)*(after-before)>0 and abs(med-before)>=abs(after-before)/2
                    rhythm_changes["persisted"]+=int(persisted)
                state["old_change"]=(old_med,med) if large else None
            state["old"]=(l,med)
            state["gaps"]=[];state["dq"]=[]
    return {"status":"EXPLORATORY_DESCRIPTIVE_ONLY","counts":dict(counts),
      "groups":{k:stats(v) for k,v in sorted(by_group.items())},
      "entropy_transitions":{a:{b:transitions[(a,b)] for b in ("low","medium","high")} for a in ("low","medium","high")},
      "rhythm_changes":dict(rhythm_changes),"within_block_incident_sequence":dict(incidents),
      "limitations":["Eight consecutive observed inter-start intervals per non-overlapping block. Known archive holes reset histories.",
       "Gap entropy measures the variety of six predefined gap bands; switching measures order-sensitive changes between bands.",
       "Low/medium/high entropy cutoffs and large rhythm change rule are descriptive conventions, not biological thresholds.",
       "Large change: median intervals differ by at least 7 days and a factor of two. Persistence assessed descriptively in next fully observed block.",
       "Blocks require repeat attendance; late-career/dropout and missing non-archive starts can bias counts. Not measured recovery, training, injury or causal effects.",
       "Disqualification sequence entropy describes observed incidents in the same block, not future behavior.",
       "No horse-level exports, outcomes prediction, odds or model changes."]}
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
    result=audit(records(),policy["excluded_months"])
    if not manifest or not result["counts"].get("blocks"):raise ValueError("No usable blocks")
    result.update(source_races=len(manifest),source_range=[manifest[0][0][:10],manifest[-1][0][:10]],
      source_manifest_sha256=digest(manifest),source_exclusions=dict(excluded))
    OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps(result["counts"],indent=2))
def self_test():
    assert entropy(["a"]*8,6)==0
    assert abs(entropy([0,1,2,3,4,5],6)-1)<1e-9
    assert switches(["a","b","a"])==1 and switches(["a","a"])==0
    assert change(7,14) and not change(3,6) and not change(10,15)
    assert audit([],{"2024-11":"missing"})["groups"]=={}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true")
    if p.parse_args().self_test:self_test()
    else:main()
