"""Retrospective seasonal reproducibility audit. No weather, model changes or individual outputs."""
import argparse
import json
import math
import random
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from statistics import mean
from research.seasonality.audit import season, dq, rank, digest, SEASONS
from turf_lab.history_sync import History, read_gzip
from turf_lab.month_history import identity

OUT = Path("research/seasonality/phase2_results.json")
PERIODS = {"2022_2024": {"2022","2023","2024"}, "2025":{"2025"}, "2026_partial":{"2026"}}
METRICS = ("dq_raw", "dq_relative_to_field", "finish_relative_to_field")

def add(groups, key, s, vals):
    a = groups.setdefault(key, {}).setdefault(s, [0,0.,0.,0.])
    a[0] += 1
    for i,v in enumerate(vals,1):
        a[i] += v

def effects(groups, years, a, b, minimum, metric):
    by_horse = defaultdict(list)
    strata = 0
    for k, ss in groups.items():
        if k[1] not in years or a not in ss or b not in ss:
            continue
        u,v = ss[a],ss[b]
        if min(u[0],v[0]) < minimum:
            continue
        by_horse[k[0]].append(v[metric]/v[0]-u[metric]/u[0])
        strata += 1
    return {h:mean(vals) for h,vals in by_horse.items()},strata

def interval(xs, seed=20261205):
    if len(xs)<30: return None
    rng=random.Random(seed)
    bs=sorted(mean(rng.choices(xs,k=len(xs))) for _ in range(300))
    return [bs[7],bs[292]]

def corr(xs,ys):
    if len(xs)<3: return None
    a,b=mean(xs),mean(ys)
    xx=sum((x-a)**2 for x in xs); yy=sum((y-b)**2 for y in ys)
    return sum((x-a)*(y-b) for x,y in zip(xs,ys))/math.sqrt(xx*yy) if xx and yy else None

def replication(first,second):
    common=sorted(first.keys() & second.keys())
    x=[first[h] for h in common]; y=[second[h] for h in common]
    nz=[(a,b) for a,b in zip(x,y) if a!=0 and b!=0]
    agreement=[float(a*b>0) for a,b in nz]
    r=corr(x,y)
    ci=None
    if len(common)>=30 and r is not None:
        rng=random.Random(20261205)
        bs=[]
        for _ in range(300):
            ix=rng.choices(range(len(common)),k=len(common))
            v=corr([x[i] for i in ix],[y[i] for i in ix])
            if v is not None: bs.append(v)
        bs.sort()
        if len(bs)>=100: ci=[bs[int(.025*len(bs))],bs[int(.975*len(bs))-1]]
    return {"same_horses":len(common),"pearson":r,"pearson_ci95":ci,
            "nonzero_pairs":len(nz),"same_sign_fraction":mean(agreement) if agreement else None,
            "same_sign_ci95":interval(agreement)}

def run(records):
    groups={"horse_year":{},"horse_year_start_distance":{},"horse_year_venue":{}}
    counts=Counter(); months=Counter(); exclusions=Counter()
    for r in records:
        day=r["date"]; y=day[:4]; s=season(day)
        ps=[p for p in r["participants"] if p.get("statut")=="PARTANT"]
        n=len(ps)
        if n<2: exclusions["small_field"]+=1;continue
        ranks=[rank(p) for p in ps]
        if sum(q is not None for q in ranks)<2: exclusions["few_classified"]+=1;continue
        ds=[float(dq(p)) for p in ps]
        # Full-field score, including unclassified runners at zero; unlike classified-only
        # relative rank this does not condition away non-completion.
        fs=[max(0.,min(1.,(n-q)/(n-1))) if q is not None else 0. for q in ranks]
        dsum,fsum=sum(ds),sum(fs)
        counts["races"]+=1;months[day[:7]]+=1
        for p,d,f in zip(ps,ds,fs):
            try: h=identity(p)
            except ValueError: exclusions["identity"]+=1;continue
            age=p.get("age");venue=r.get("venue");start=r.get("start_type");dist=r.get("distance_m")
            if not age: exclusions["age"]+=1;continue
            vals=(d,d-(dsum-d)/(n-1),f-(fsum-f)/(n-1))
            key=(h,y,age)
            add(groups["horse_year"],key,s,vals)
            if start and dist: add(groups["horse_year_start_distance"],key+(start,int(dist)//400),s,vals)
            if venue: add(groups["horse_year_venue"],key+(venue,),s,vals)
            counts["starts"]+=1
    result={}
    for scheme,group in groups.items():
        result[scheme]={}
        for minimum in (1,2):
            contrasts={}
            for a,b in combinations(SEASONS,2):
                comparisons={}
                for i,m in enumerate(METRICS,1):
                    estimates={};periods={}
                    for period,years in PERIODS.items():
                        e,strata=effects(group,years,a,b,minimum,i)
                        xs=list(e.values())
                        estimates[period]=e
                        periods[period]={"horses":len(xs),"matched_strata":strata,
                            "delta":mean(xs) if xs else None,"ci95":interval(xs)}
                    comparisons[m]={"periods":periods,"replication":{
                        p:replication(estimates["2022_2024"],estimates[p])
                        for p in ("2025","2026_partial")}}
                contrasts[a+"_to_"+b]=comparisons
            result[scheme][str(minimum)]=contrasts
    return {"status":"EXPLORATORY_DESCRIPTIVE_ONLY","counts":dict(counts),"months":dict(sorted(months.items())),
        "exclusions":dict(exclusions),"comparisons":result,
        "primary":"horse_year_start_distance, minimum 2 starts per season per stratum, field-relative outcomes",
        "notes":[
           "Same horse/calendar year/age, then either broad distance band (400m) and start type or same venue. Horse-year alone is sensitivity only.",
           "Field-relative outcomes remove race-level mean, not opponent quality, trainer decisions or changing fitness.",
           "Each horse has equal weight within a period. Delta is second minus first season.",
           "Positive dq delta is more disqualifications; positive finish score delta is better relative finish.",
           "Cross-period comparisons reuse only horses present in both; selection bias and survival bias remain.",
           "2026 is partial and 2025/2026 retrospectively inspected; intervals are unadjusted exploratory horse bootstrap, not evidence of predictive utility.",
           "No weather, odds, horse-specific published coefficients, prediction or production changes."]}

def main():
    policy=json.loads(Path("config/full_history_protocol.json").read_text())
    hist=History();manifest=[]; exclusions=Counter()
    def records():
        for rid,meta in sorted(hist.entries.items()):
            day=rid[:10]
            if not "2022-01-01"<=day<="2026-09-30": continue
            if day[:7] in policy["excluded_months"] or rid in policy["excluded_races"]:
                exclusions["policy_exclusion"]+=1;continue
            r=read_gzip(meta["file"],meta["sha256"])
            if r["race_id"]!=rid or r["date"]!=day or r.get("country")!="FRA":
                raise ValueError("Archive mismatch "+rid)
            manifest.append((rid,meta["sha256"]))
            yield r
    result=run(records())
    if not manifest: raise ValueError("No archives found")
    result.update(source_races=len(manifest),source_range=[manifest[0][0][:10],manifest[-1][0][:10]],
                  source_manifest_sha256=digest(manifest),source_exclusions=dict(exclusions))
    OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps({k:result[k] for k in ("status","counts","source_races","source_range","source_manifest_sha256")},indent=2))

def self_test():
    g={}
    for s,d in (("winter",0.),("summer",1.)):
        for _ in range(2):
            add(g,("a","2023",5,"AUTO",5),s,(d,d,d))
    e,n=effects(g,{"2023"},"winter","summer",2,1)
    assert e=={"a":1.} and n==1
    assert effects(g,{"2023"},"winter","summer",3,1)==({},0)
    assert corr([1,2,3],[3,2,1])==-1.
    assert replication({"a":1.},{"a":-1.})["same_sign_fraction"]==0.
    assert interval([1.]*30)==[1.,1.]

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true")
    if p.parse_args().self_test: self_test()
    else: main()
