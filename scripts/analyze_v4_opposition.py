"""Research-only decomposition of the opposition block and frozen future comparison.

The first 49 races are exploratory. Fixed perturbations are declared before
the eligible dates. Future comparisons are deterministic replays of immutable
original prestart inputs, NOT newly archived prestart candidate forecasts.
No fitting, betting recommendations, or production model changes.
"""
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean
import numpy as np
from scripts.analyze_v4_errors import INITIAL_RACES, OUT, SOURCE, read, diagnose, softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated, residual_dq
from turf_lab.pilot import vector
from turf_lab.stage_ranking import strengths
from turf_lab.history_sync import History
from turf_lab.evidence import dump

NAMES={5:"relative_elo",6:"log_classified_starts",7:"shrunk_dq_rate",8:"dq_posterior_sd"}
CUTOFF="2026-12-02"
TARGET=151
CANDIDATES={"primary_opposition_25":{5:.25,6:.25,7:.25,8:.25},
            "secondary_opposition_form_25":{5:.25,6:.25,7:.25,8:.25,45:.25}}
PROTOCOL={"eligible_date_from":CUTOFF,"target_new_verified":TARGET,
          "candidates":CANDIDATES,"primary":"primary_opposition_25",
          "primary_endpoint":"paired final winner logloss",
          "secondary_endpoints":["winner Brier","winner top1","unordered Top5 overlap","unordered Top5 exact","ordered conditional logloss"],
          "no_tuning_on_future":True,"no_automatic_promotion":True,
          "analysis_type":"frozen counterfactual on original prestart inputs",
          "research_only":True}

def scales(mapping):
    a=np.ones(94)
    for i,factor in mapping.items():a[i]=a[i+47]=factor
    return a

def ranking_metrics(stage, truth, limit):
    w=strengths(stage,[1]*5)
    best,_=joint_best(w,limit)
    remaining=list(range(w.shape[1])); loss=[]
    for j,i in enumerate(truth):
        loss.append(-math.log(max(1e-300,float(w[j,i]/sum(w[j,k] for k in remaining)))))
        remaining.remove(i)
    return {"top5_overlap":len(set(best)&set(truth)),"top5_exact":int(set(best)==set(truth)),
            "ordered_logloss":sum(loss),"position_conditional_losses":loss},best

def prepare(race,source,objects,activation,bundle):
    hs=race["horses"]; nums=[h["number"] for h in hs]
    truth=[nums.index(n) for n in race["real_top5"]]
    win=objects["winner"]; rank=objects["ranking"]
    x=np.asarray([vector(h["frozen_features"],win["model"]["transform"]) for h in hs])
    rx=np.asarray([vector(h["frozen_features"],{"mean":rank["mean"],"scale":rank["scale"]}) for h in hs])
    ww=np.asarray(win["model"]["weights"])/win["temperature"]
    rw=np.asarray(rank["coefficients"])/np.asarray(rank["temperatures"])[:,None]
    saved=read(source)
    if saved.get("race_id")!=race["race_id"] or saved["evidence"]["quotes"] is not None:
        raise ValueError("Unexpected immutable source or market branch")
    key=saved["research_improvements"]["race_context"]["selected_group"]
    temp=bundle["race_context"]["groups"][key]["temperature"] if key is not None else 1.
    dq={h["number"]:h["dq_probability"] for h in hs}
    coef=activation["coefficient"]
    limit=bundle["quinte"]["shortlist_limit"]
    def evaluate(mapping):
        mask=scales(mapping)
        s=x@(ww*mask)
        base=softmax(s)
        context=softmax(s/temp)
        p=residual_dq(dict(zip(nums,context.tolist())),dq,coef)
        pp=np.array([p[n] for n in nums]); i=truth[0]
        metrics={"winner_logloss":-math.log(max(1e-300,pp[i])),
                 "winner_brier":float(sum((v-int(j==i))**2 for j,v in enumerate(pp))),
                 "winner_top1":int(nums[int(np.argmax(pp))]==nums[i])}
        rr,selection=ranking_metrics((rw*mask)@rx.T,truth,limit)
        return {**metrics,**rr},pp,selection,base
    baseline,p,selected,base=evaluate({})
    if not np.allclose(p,[h["winner_probability"] for h in hs],rtol=0,atol=1e-9):
        raise ValueError("Final winner baseline did not reproduce")
    if sorted(nums[j] for j in selected)!=sorted(race["unordered_top5"]):
        raise ValueError("Top5 baseline did not reproduce")
    if not math.isclose(base[truth[0]],race["winner_pipeline"]["raw_47"]["actual_winner_probability"],abs_tol=1e-9):
        raise ValueError("Raw baseline mismatch")
    return evaluate,baseline,x,ww,rx,rw,nums,truth

def summarize(rows):
    if not rows:return None
    keys=["winner_logloss","winner_brier","winner_top1","top5_overlap","top5_exact","ordered_logloss"]
    return {**{k:mean(r[k] for r in rows) for k in keys},
            "position_conditional_losses":[mean(r["position_conditional_losses"][i] for r in rows) for i in range(5)],
            "races":len(rows)}

def paired_interval(rows):
    # Day-cluster bootstrap, descriptive only until target reached.
    days=defaultdict(list)
    for r in rows:days[r["race_id"][:10]].append(r["candidate"]["winner_logloss"]-r["baseline"]["winner_logloss"])
    if len(days)<10:return None
    sums=np.array([sum(v) for v in days.values()]); counts=np.array([len(v) for v in days.values()])
    ids=np.random.default_rng(20261201).integers(0,len(days),size=(2000,len(days)))
    draws=sums[ids].sum(axis=1)/counts[ids].sum(axis=1)
    return [float(v) for v in np.quantile(draws,[.025,.975])]

def exploratory():
    scores={r["race_id"]:r for r in read(SOURCE)["scored"]}
    races=read(OUT/"initial49_races.json")
    if len(races)!=49 or set(r["race_id"] for r in races)!=set(INITIAL_RACES):
        raise ValueError("Wrong exploratory sample")
    objects,_=frozen(); activation,bundle,_=activated()
    aggregate=defaultdict(list); details=[]; values=defaultdict(list)
    gaps=defaultdict(list); counts=defaultdict(list)
    for race in races:
        ev,baseline,x,ww,rx,rw,nums,truth=prepare(race,scores[race["race_id"]]["source"],objects,activation,bundle)
        aggregate["baseline"].append(baseline)
        h=race["horses"]; winner=truth[0]; fav=nums.index(race["v4_favorite"])
        rec={"race_id":race["race_id"],"winner":nums[winner],"favorite":nums[fav],
             "baseline":baseline,"perturbations":{},"opposition_logit_gap":{}}
        for i,name in NAMES.items():
            raw=[horse["frozen_features"][i] for horse in h]
            if any(v is None or not math.isfinite(v) for v in raw):raise ValueError("Unexpected opposition missing value")
            values[name].extend(raw)
            if winner!=fav:
                gap=float((x[winner,i]-x[fav,i])*ww[i]+(x[winner,i+47]-x[fav,i+47])*ww[i+47])
                gaps[name].append(gap);rec["opposition_logit_gap"][name]=gap
            for factor in (0.,.25,.5,.75,1.):
                key=f"{name}:{factor:g}"
                m,_,_,_=ev({i:factor})
                aggregate[key].append(m);rec["perturbations"][key]=m
        for key,mapping in CANDIDATES.items():
            m,_,_,_=ev(mapping);aggregate[key].append(m);rec["perturbations"][key]=m
        for horse in h:
            f=horse["frozen_features"]; label=horse["dq_label"]
            band="0" if f[6]==0 else "1-3" if f[6]<=math.log1p(3)+1e-8 else "4-10" if f[6]<=math.log1p(10)+1e-8 else "11+"
            counts[band].append({"elo":f[5],"winner":int(horse["number"]==race["actual_winner"]),
                                 "expected_win":horse["winner_probability"],"selected":horse["unordered_top5_selected"],
                                 "dq":label,"top5":horse["actual_rank"] in (1,2,3,4,5)})
        details.append(rec)
    bands={}
    for k,v in counts.items():
        known=[x["dq"] for x in v if x["dq"] is not None]
        bands[k]={"horses":len(v),"mean_elo":mean(x["elo"] for x in v),
                  "wins":sum(x["winner"] for x in v),"expected_wins":sum(x["expected_win"] for x in v),
                  "top5":sum(x["top5"] for x in v),"selected":sum(x["selected"] for x in v),
                  "dq_rate_known":mean(known) if known else None}
    result={"races":49,"research_only":True,"model_modified":False,
            "opposition_feature_definitions":NAMES,
            "training_reference":{name:{"mean":objects["winner"]["model"]["transform"]["mean"][i],
                  "sd":objects["winner"]["model"]["transform"]["scale"][i],
                  "weight":objects["winner"]["model"]["weights"][i]} for i,name in NAMES.items()},
            "observed_feature_distributions":{k:{"mean":mean(v),"sd":float(np.std(v)),"zero_count":sum(x==0 for x in v),
                  "q05":float(np.quantile(v,.05)),"median":float(np.median(v)),"q95":float(np.quantile(v,.95))}
                  for k,v in values.items()},
            "winner_missed_mean_logit_gap":{k:mean(v) for k,v in gaps.items()},
            "archive_classified_starts_bands":bands,
            "sensitivity":{k:summarize(v) for k,v in aggregate.items()},
            "protocol":PROTOCOL,
            "limitations":["Archive classified starts are not verified lifetime experience.",
                           "Elo is relative to the field and based on classified finishes, not direct race earnings.",
                           "Distribution shifts may reflect population, time and history coverage, not proven defects.",
                           "Same exploratory 49 races; no causal claims or independent improvement."]}
    dump(OUT/"phase3_opposition.json",result);dump(OUT/"phase3_opposition_races.json",details)
    print(json.dumps({k:v for k,v in result.items() if k!="sensitivity"},indent=2),flush=True)

def future():
    report=read(SOURCE)
    selected=sorted((r for r in report["scored"] if r["race_id"][:10]>=CUTOFF and r["race_id"] not in INITIAL_RACES),key=lambda r:r["race_id"])
    objects,_=frozen(); activation,bundle,_=activated()
    hist=History(); cache={}; results=[]; errors=[]
    # No retrospective candidate parameter selection on these outcomes.
    for item in selected:
        try:
            path=Path(item["source"]); saved=read(path); generated=datetime.fromisoformat(saved["generated_at"])
            if generated.date().isoformat()<CUTOFF:raise ValueError("Input capture predates protocol cutoff")
            day=item["race_id"][:10]
            if day not in cache:cache[day]=hist.day(day)
            race=diagnose(path,cache[day],objects)
            ev,base,*_=prepare(race,path,objects,activation,bundle)
            results.append({"race_id":item["race_id"],"baseline":base,
                            "candidates":{k:ev(m)[0] for k,m in CANDIDATES.items()}})
        except Exception as e:errors.append({"race_id":item["race_id"],"error":repr(e)})
    primary=[{"race_id":r["race_id"],"baseline":r["baseline"],"candidate":r["candidates"][PROTOCOL["primary"]]} for r in results]
    summary={"protocol":PROTOCOL,"eligible":len(selected),"evaluated":len(results),
             "errors":errors,"baseline":summarize([r["baseline"] for r in results]),
             "candidates":{k:summarize([r["candidates"][k] for r in results]) for k in CANDIDATES},
             "primary_paired_mean_delta":mean(r["candidate"]["winner_logloss"]-r["baseline"]["winner_logloss"] for r in primary) if primary else None,
             "primary_paired_day_bootstrap_95":paired_interval(primary),
             "target_reached":len(results)>=TARGET,"promotion_allowed":False,"model_modified":False,
             "note":"Retrospective deterministic replay of original prestart inputs using predeclared perturbations; not separately saved live candidate predictions."}
    dump(OUT/"phase3_future_summary.json",summary);dump(OUT/"phase3_future_races.json",results)
    print(json.dumps(summary,indent=2),flush=True)
    if errors:raise SystemExit(1)

if __name__=="__main__":
    import sys
    if "--future" in sys.argv:future()
    else:exploratory()
