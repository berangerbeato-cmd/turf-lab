"""Research-only multi-intervention PFI, separate from fixed PFI-1 and V4."""
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean
import numpy as np
from scripts.analyze_v4_errors import INITIAL_RACES, OUT, SOURCE, read, diagnose
from scripts.analyze_v4_opposition import prepare, summarize
from scripts.pfi_prototype import fingerprint, decision, MIN_TRAIN, MIN_DAYS
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.history_sync import History
from turf_lab.evidence import dump

DEST=OUT/"pfi_multi"
ACTIONS={"unchanged":{},"no_elo":{5:0.},"opposition_25":{5:.25,6:.25,7:.25,8:.25},
         "form_25":{45:.25},"opposition_form_25":{5:.25,6:.25,7:.25,8:.25},
         "gains_25":{43:.25},"class_25":{44:.25},"reliability_25":{46:.25}}
ACTIONS["opposition_form_25"][45]=.25
CUTOFF="2026-12-03"
# Two selection objectives, kept distinct. Ordered loss is conditional joint log loss.
OBJECTIVES={"winner":"winner_logloss","rank":"ordered_logloss"}
PROTOCOL={"version":"pfi_multi_research_1","actions":ACTIONS,"cutoff":CUTOFF,
          "fixed_training_races":INITIAL_RACES,"primary_endpoint":"paired winner logloss",
          "secondary_endpoint":"paired ordered logloss","no_future_refitting":True,
          "no_automatic_promotion":True,"research_only":True,"model_modified":False,
          "selection_thresholds":{"winner":.02,"rank":.1},
          "selection":"regularized regression or local residual correction; choose largest predicted benefit if supported",
          "comparison":"same race sample; static best learned on prior sample only; retrospective oracle not predictive",
          "capture":"replay of immutable prestart inputs, not separate live candidate captures"}

def entry(race,source,objects,activation,bundle):
    ev,base,*_=prepare(race,source,objects,activation,bundle)
    _,p,_,_=ev({})
    metrics={"unchanged":base}; fingerprints={}
    for name,mapping in ACTIONS.items():
        if name=="unchanged":continue
        alt,q,_,_=ev(mapping)
        metrics[name]=alt
        fingerprints[name]=fingerprint(race["horses"],p,q)
    return {"race_id":race["race_id"],"metrics":metrics,"fingerprints":fingerprints}

def select(memory,row,objective):
    metric=OBJECTIVES[objective]; threshold=PROTOCOL["selection_thresholds"][objective]
    gains={}; estimates={}
    for name in ACTIONS:
        if name=="unchanged":continue
        m=[{"race_id":r["race_id"],"fingerprint":r["fingerprints"][name],
            "observed_gain":r["metrics"]["unchanged"][metric]-r["metrics"][name][metric]} for r in memory]
        gains[name]=mean(x["observed_gain"] for x in m)
        estimates[name]=decision(m,row["fingerprints"][name])
    def choose(key):
        eligible=[n for n in estimates if estimates[n]["support"] and estimates[n][key]>threshold]
        return max(eligible,key=lambda n:estimates[n][key]) if eligible else "unchanged"
    static=max(gains,key=gains.get)
    return {"static_prior_best":static if gains[static]>0 else "unchanged",
            "linear":choose("linear_gain"),"pfi":choose("pfi_gain"),
            "oracle":min(ACTIONS,key=lambda n:row["metrics"][n][metric]),
            "estimates":{n:{"linear_gain":v["linear_gain"],"pfi_gain":v["pfi_gain"],
                           "support":v["support"],"nearest_distance":v["nearest_distance"],
                           "neighbors":v["neighbors"]} for n,v in estimates.items()}}

def evaluated(memory,row):
    return {**row,"training_races":len(memory),
            "decisions":{o:select(memory,row,o) for o in OBJECTIVES}}

def summary(rows):
    if not rows:return None
    static={n:summarize([r["metrics"][n] for r in rows]) for n in ACTIONS}
    policy={}
    for objective in OBJECTIVES:
        policy[objective]={}
        for name in ("static_prior_best","linear","pfi","oracle"):
            chosen=[r["decisions"][objective][name] for r in rows]
            metrics=summarize([r["metrics"][n] for r,n in zip(rows,chosen)])
            metrics["actions"]=dict(Counter(chosen))
            policy[objective][name]=metrics
    return {"static":static,"policy":policy,"races":len(rows)}

def initial():
    data=read(OUT/"initial49_races.json")
    if len(data)!=49 or set(r["race_id"] for r in data)!=set(INITIAL_RACES):
        raise ValueError("Invalid exploratory source")
    scores={r["race_id"]:r["source"] for r in read(SOURCE)["scored"]}
    objects,_=frozen();activation,bundle,_=activated()
    memory=[entry(r,scores[r["race_id"]],objects,activation,bundle) for r in sorted(data,key=lambda r:r["race_id"])]
    rows=[]
    for row in memory:
        day=row["race_id"][:10]; prior=[r for r in memory if r["race_id"][:10]<day]
        if len(prior)<MIN_TRAIN or len({r["race_id"][:10] for r in prior})<MIN_DAYS:continue
        rows.append(evaluated(prior,row))
    result={"protocol":PROTOCOL,"memory_size":len(memory),"exploratory":summary(rows),
            "excluded_warmup":len(memory)-len(rows),
            "limitations":["Action library selected after examining initial 49; all initial comparisons exploratory.",
                           "Fingerprints reuse prestart data only; historical outcomes used to estimate gains.",
                           "Rank policy optimizes joint ordered log loss, not wagering or exact place accuracy.",
                           "Each action is a frozen coefficient perturbation, not a causal explanation.",
                           "Many actions create multiple-comparison risk. No automatic selection for production."]}
    dump(DEST/"memory.json",memory);dump(DEST/"initial_rows.json",rows);dump(DEST/"summary.json",result)
    print(result,flush=True)

def future():
    import json
    memory=read(DEST/"memory.json")
    if len(memory)!=49 or set(r["race_id"] for r in memory)!=set(INITIAL_RACES):raise ValueError("Invalid memory")
    if read(DEST/"summary.json")["protocol"]!=json.loads(json.dumps(PROTOCOL)):raise ValueError("Protocol changed")
    scores=read(SOURCE)["scored"];objects,_=frozen();activation,bundle,_=activated()
    hist=History();cache={};rows=[];errors=[]
    for item in sorted(scores,key=lambda r:r["race_id"]):
        rid=item["race_id"];day=rid[:10]
        if day<CUTOFF or rid in INITIAL_RACES:continue
        try:
            path=Path(item["source"]);saved=read(path)
            if datetime.fromisoformat(saved["generated_at"]).date().isoformat()<CUTOFF:raise ValueError("Capture predates cutoff")
            if day not in cache:cache[day]=hist.day(day)
            race=diagnose(path,cache[day],objects)
            rows.append(evaluated(memory,entry(race,path,objects,activation,bundle)))
        except Exception as e:errors.append({"race_id":rid,"error":repr(e)})
    dump(DEST/"future_rows.json",rows)
    dump(DEST/"future_summary.json",{"protocol":PROTOCOL,"evaluated":len(rows),"errors":errors,
                                    "metrics":summary(rows),"promotion_allowed":False,"model_modified":False})
    if errors:raise SystemExit(1)

if __name__=="__main__":
    import sys
    if "--future" in sys.argv:future()
    else:initial()
