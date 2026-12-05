"""Aggregate descriptive subgroup analysis of seasonal horse outcomes, no forecasts."""
import argparse
import json
import math
import re
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from statistics import mean, stdev, NormalDist
from research.seasonality.audit import season, dq, rank, digest, SEASONS
from research.seasonality.phase2 import add, PERIODS, METRICS
from turf_lab.history_sync import History, read_gzip
from turf_lab.month_history import identity

OUT=Path("research/seasonality/phase3_results.json")
MIN_HORSES=30
MIN_STARTS=2
FAMILIES=("age","sex","race_class","age_sex")
def age_group(age):
    if age<=3:return "2–3"
    if age<=5:return "4–5"
    if age<=8:return "6–8"
    return "9+"
def sex_group(p):
    value=str(p.get("sexe") or "").upper()
    return {"FEMELLES":"F","FEMELLE":"F","F":"F","MALES":"M","MALE":"M","M":"M",
            "HONGRES":"H","HONGRE":"H","H":"H"}.get(value,"UNKNOWN")
def class_group(r):
    course=r.get("course") or {}
    m=re.search(r"\bCourse\s+([A-G])\b",str(course.get("conditions") or ""),re.I)
    if not m:return "UNKNOWN"
    return {"A":"A–C","B":"A–C","C":"A–C","D":"D–E","E":"D–E","F":"F–G","G":"F–G"}[m.group(1).upper()]

def summary(xs,z):
    n=len(xs)
    if n<MIN_HORSES:return {"horses":n,"delta":None,"ci95":None,"familywise_ci":None}
    m=mean(xs);se=stdev(xs)/math.sqrt(n)
    return {"horses":n,"delta":m,"ci95":[m-1.96*se,m+1.96*se],
            "familywise_ci":[m-z*se,m+z*se]}

def subgroup_contrasts(groups,scheme):
    # Each horse contributes one mean contrast in each period/category.
    # Dependence from repeat starts is handled at horse level, not start level.
    est=defaultdict(lambda:defaultdict(list))
    for k,ss in groups.items():
        h,y,age,sex,cls=k[:5]
        period=next((p for p,yrs in PERIODS.items() if y in yrs),None)
        if period is None:continue
        cats={"age":age_group(age),"sex":sex,"race_class":cls,"age_sex":age_group(age)+"/"+sex}
        for a,b in combinations(SEASONS,2):
            if a not in ss or b not in ss:continue
            u,v=ss[a],ss[b]
            if min(u[0],v[0])<MIN_STARTS:continue
            for family,cat in cats.items():
                if "UNKNOWN" in cat:continue
                for i,metric in enumerate(METRICS,1):
                    est[(family,cat,a+"_to_"+b,metric,period)][h].append(v[i]/v[0]-u[i]/u[0])
    # Bonferroni within each scheme (including all reported contrasts and periods).
    tests=max(1,sum(len(v)>=MIN_HORSES for v in est.values()))
    z=NormalDist().inv_cdf(1-.05/(2*tests))
    out={}
    for (fam,cat,contrast,metric,period),hs in sorted(est.items()):
        xs=[mean(v) for v in hs.values()]
        row=summary(xs,z)
        row["matched_strata"]=sum(len(v) for v in hs.values())
        out.setdefault(fam,{}).setdefault(cat,{}).setdefault(contrast,{}).setdefault(metric,{})[period]=row
    return {"scheme":scheme,"familywise_tests":tests,"groups":out}

def run(records):
    # Course class matching is kept separate from the coverage-maximizing scheme.
    contexts={"start_distance_class":{},"venue_class":{}}
    all_count=Counter();coverage=Counter();months=Counter();labels=Counter()
    for r in records:
        day=r["date"]; y=day[:4]; s=season(day)
        ps=[p for p in r["participants"] if p.get("statut")=="PARTANT"];n=len(ps)
        if n<2:continue
        ranks=[rank(p) for p in ps]
        if sum(q is not None for q in ranks)<2:continue
        d=[float(dq(p)) for p in ps]
        f=[max(0.,min(1.,(n-q)/(n-1))) if q is not None else 0. for q in ranks]
        ds,fs=sum(d),sum(f);cls=class_group(r)
        all_count["races"]+=1;months[day[:7]]+=1
        for p,du,fu in zip(ps,d,f):
            all_count["starts_seen"]+=1
            try:h=identity(p);age=int(p.get("age") or 0)
            except (ValueError,TypeError):continue
            if age<=0:continue
            sex=sex_group(p);labels["sex:"+str(p.get("sexe") or "")]+=1
            coverage["valid_identity_age"]+=1;coverage["known_sex"]+=sex!="UNKNOWN";coverage["known_class"]+=cls!="UNKNOWN"
            key=(h,y,age,sex,cls)
            vals=(du,du-(ds-du)/(n-1),fu-(fs-fu)/(n-1))
            start=r.get("start_type");dist=r.get("distance_m");venue=r.get("venue")
            if start and dist:
                add(contexts["start_distance_class"],key+(start,int(dist)//400),s,vals)
                coverage["start_distance"]+=1
            if venue:
                add(contexts["venue_class"],key+(venue,),s,vals)
                coverage["venue"]+=1
    if not all_count["races"]:raise ValueError("No usable archive")
    return {"status":"EXPLORATORY_DESCRIPTIVE_ONLY","counts":dict(all_count),"coverage":dict(coverage),
            "sex_source_values":dict(labels),"months":dict(sorted(months.items())),
            "primary":"start_distance_class; spring_to_summer and spring_to_autumn, two starts per season within matched strata",
            "results":{k:subgroup_contrasts(v,k) for k,v in contexts.items()},
            "notes":["Exact horse/year/age/sex/class band, plus either start type and 400m distance band or venue.",
              "Unknown sex/class retained for other families and their own group labels are excluded.",
              "All six contrasts and all three periods were inspected; 2026 is partial.",
              "Report equal-horse-weight means and approximate horse-cluster normal intervals; Bonferroni within scheme corrects for reported comparisons, not all prior exploratory work.",
              "Positive dq delta is more disqualifications; positive finish delta is better relative finish score.",
              "Group estimates are not formal interaction tests or causal effects. Selection of repeat starters and unmeasured factors can confound them.",
              "No weather, odds, horse-level output, prediction, model coefficient or production change."]}

def main():
    policy=json.loads(Path("config/full_history_protocol.json").read_text())
    hist=History();manifest=[];excluded=Counter()
    def records():
        for rid,meta in sorted(hist.entries.items()):
            day=rid[:10]
            if not "2022-01-01"<=day<="2026-09-30":continue
            if day[:7] in policy["excluded_months"] or rid in policy["excluded_races"]:
                excluded["policy_exclusion"]+=1;continue
            r=read_gzip(meta["file"],meta["sha256"])
            if r["race_id"]!=rid or r["date"]!=day or r.get("country")!="FRA":raise ValueError("Archive mismatch "+rid)
            manifest.append((rid,meta["sha256"]))
            yield r
    result=run(records())
    result.update(source_races=len(manifest),source_range=[manifest[0][0][:10],manifest[-1][0][:10]],
                  source_manifest_sha256=digest(manifest),source_exclusions=dict(excluded))
    OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps({k:result[k] for k in ("status","counts","coverage","source_races")},indent=2))

def self_test():
    assert age_group(3)=="2–3" and age_group(8)=="6–8"
    assert sex_group({"sexe":"HONGRES"})=="H"
    assert class_group({"course":{"conditions":"Course D - test"}})=="D–E"
    g={}
    for h in range(30):
        for s,v in (("spring",0.),("summer",1.)):
            for _ in range(2):add(g,(str(h),"2024",4,"H","A–C","AUTO",5),s,(v,v,v))
    row=subgroup_contrasts(g,"test")["groups"]["age"]["4–5"]["spring_to_summer"]["dq_raw"]["2022_2024"]
    assert row["horses"]==30 and row["delta"]==1. and row["familywise_ci"]==[1.,1.]
    assert summary([1.]*29,2)["delta"] is None

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true")
    if p.parse_args().self_test:self_test()
    else:main()
