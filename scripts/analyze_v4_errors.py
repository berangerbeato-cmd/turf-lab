"""Read-only post-race diagnosis of the first 49 frozen V4 cohort forecasts.

No training, odds, selection recommendations, or modification of source evidence.
All ablations are sensitivity experiments on fixed coefficients, not refits.
"""
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean

import numpy as np
from scripts.score_v4_integrated_prospective import confirm
from scripts.score_history_repair_prospective import verified_top5
from scripts.train_v4_full import matrix_for
from turf_lab.v4_multifeature_inference import enhanced_frame, frozen
from turf_lab.history_sync import History
from turf_lab.pilot import vector
from turf_lab.stage_ranking import greedy, strengths
from turf_lab.v4_next_research import dq_label
from turf_lab.evidence import dump

SOURCE = Path("reports/v4_integrated/prospective_scores.json")
OUT = Path("reports/v4_error_analysis")
INITIAL_RACES = ["2026-11-22_R10C1","2026-11-22_R12C3","2026-11-22_R1C1","2026-11-23_R1C8","2026-11-24_R4C3","2026-11-24_R4C4","2026-11-24_R4C5","2026-11-25_R4C6","2026-11-25_R4C8","2026-11-26_R1C6","2026-11-26_R1C7","2026-11-26_R4C1","2026-11-26_R4C2","2026-11-27_R1C1","2026-11-27_R1C2","2026-11-27_R1C3","2026-11-27_R5C1","2026-11-27_R5C2","2026-11-27_R5C3","2026-11-27_R5C4","2026-11-27_R5C5","2026-11-27_R6C3","2026-11-28_R1C1","2026-11-28_R1C2","2026-11-28_R1C3","2026-11-28_R1C4","2026-11-28_R1C5","2026-11-28_R6C1","2026-11-28_R6C2","2026-11-28_R6C4","2026-11-28_R6C5","2026-11-29_R13C7","2026-11-29_R13C8","2026-11-29_R14C10","2026-11-29_R15C7","2026-11-29_R16C7","2026-11-29_R16C8","2026-11-29_R8C8","2026-11-29_R8C9","2026-11-30_R1C1","2026-11-30_R1C3","2026-11-30_R1C5","2026-11-30_R6C1","2026-11-30_R6C2","2026-11-30_R6C3","2026-11-30_R6C5","2026-11-30_R6C6","2026-11-30_R6C7","2026-11-30_R6C8"]
GROUPS = {
    "recent_history": list(range(5)), "opposition": list(range(5,9)),
    "driver": list(range(9,13)), "trainer": list(range(13,17)),
    "equipment": list(range(17,29)), "age_sex": list(range(29,34)),
    "driver_horse_tandem": list(range(34,38)), "dq20": list(range(38,42)),
    "corrected_speed": [42], "prior_gains": [43], "relative_class": [44],
    "weighted_form": [45], "data_reliability": [46],
}
def read(p):
    return json.loads(Path(p).read_text())

def softmax(x):
    x=np.asarray(x,float); v=np.exp(x-x.max()); return v/v.sum()

def marginals(w):
    """Exact stage marginals by dynamic programming over removed runner sets."""
    n=w.shape[1]; out=np.zeros((5,n)); states={0:1.}
    for stage in range(5):
        nxt={}
        for mask, mass in states.items():
            keep=[i for i in range(n) if not mask>>i&1]
            denom=sum(w[stage,i] for i in keep)
            for i in keep:
                p=mass*w[stage,i]/denom
                out[stage,i]+=p
                if stage<4:
                    key=mask|(1<<i)
                    nxt[key]=nxt.get(key,0.)+p
        states=nxt
    if not np.allclose(out.sum(axis=1),1.,atol=1e-9):
        raise ValueError("Invalid rank marginal normalization")
    return out

def group_contributions(a,b,weights):
    diff=(a-b)*weights
    return {k:float(sum(diff[j]+diff[j+47] for j in indices))
            for k,indices in GROUPS.items()}

def loss(p,i):
    return -math.log(max(1e-15,float(p[i])))

def diagnose(path, history, objects):
    saved,pred,p4,p3=confirm(path)
    truth,status=verified_top5(history,pred,saved["generated_at"])
    if status!="VERIFIED_OFFICIAL": raise ValueError(status)
    official=next(r for r in history["records"] if r["race_id"]==saved["race_id"])
    final={p["numPmu"]:p for p in official["participants"]}
    repair=read(path.parent/"history_repair_shadow_v1_1.json")
    speed=read(path.parent/"v4_speed_context.json")
    aux=read(path.parent/"v4_aux_context.json")
    rows,unresolved,_,_,_=enhanced_frame(pred,repair,speed,aux,path.parent/"prediction.json",
                                         datetime.fromisoformat(saved["generated_at"]))
    active=[r for r in rows if not r["non_runner"]]
    nums=[r["number"] for r in active]; idx={n:i for i,n in enumerate(nums)}
    win=objects["winner"]; model=win["model"]
    x=np.asarray([vector(r["features"],model["transform"]) for r in active])
    weights=np.asarray(model["weights"])/win["temperature"]
    if x.shape[1]!=94 or len(weights)!=94: raise ValueError("Unexpected feature width")
    raw=x@weights; base=softmax(raw)
    ranker=objects["ranking"]
    rx=matrix_for({"runners":rows},np.asarray(ranker["mean"]),np.asarray(ranker["scale"]))
    rw=np.asarray(ranker["coefficients"])/np.asarray(ranker["temperatures"])[:,None]
    stage=rx@rw.T
    w=strengths(stage.T,[1]*5)
    marg=marginals(w)
    ordered=[nums[i] for i in greedy(w,5)]
    final_p=np.array([p4[n] for n in nums])
    ctx=saved["research_improvements"]["race_context"]["calibrated_probability_by_runner"]
    context=np.array([ctx[str(n)] for n in nums])
    dq=saved["research_improvements"]["disqualification"]["probability_by_runner"]
    win_order=sorted(nums,key=lambda n:(-p4[n],n))
    real_winner=truth[0]; wi=idx[real_winner]; fi=idx[win_order[0]]
    group=group_contributions(x[wi],x[fi],weights)
    if not math.isclose(sum(group.values()),float(raw[wi]-raw[fi]),abs_tol=1e-8):
        raise ValueError("Winner logit decomposition mismatch")
    ablations={}
    for name,indices in GROUPS.items():
        cols=indices+[i+47 for i in indices]
        p=softmax(raw-x[:,cols]@weights[cols])
        ablations[name]={"raw_winner_rank":int(1+sum(v>p[wi] for v in p)),
                         "raw_winner_log_loss_delta":loss(p,wi)-loss(base,wi),
                         "raw_argmax_changed":bool(np.argmax(p)!=np.argmax(base))}
    position=[]
    for j,n in enumerate(truth):
        i=idx[n]; expected=ordered[j]; e=idx[expected]
        # True-prefix diagnostic is explicitly retrospective and not a forecast.
        keep=[idx[k] for k in nums if k not in truth[:j]]
        cp=softmax(stage[keep,j]); trueprob=float(cp[keep.index(i)])
        best=keep[int(np.argmax(cp))]
        contributions=group_contributions(rx[i],rx[best],rw[j])
        sensitivity={}
        for name,indices in GROUPS.items():
            cols=indices+[k+47 for k in indices]
            altered=stage[keep,j]-rx[np.ix_(keep,cols)]@rw[j,cols]
            pp=softmax(altered)
            sensitivity[name]=loss(pp,keep.index(i))-loss(cp,keep.index(i))
        position.append({"position":j+1,"actual":n,"greedy_forecast":expected,
                         "exact_match":expected==n,"actual_marginal_probability":float(marg[j,i]),
                         "forecast_marginal_probability":float(marg[j,e]),
                         "true_prefix_conditional_probability":trueprob,
                         "true_prefix_best":nums[best],
                         "true_prefix_group_logit_gap":contributions,
                         "true_prefix_neutralization_logloss_delta":sensitivity})
    horses=[]
    for r in active:
        n=r["number"]; i=idx[n]; p=final[n]; rank=p.get("ordreArrivee")
        label=dq_label(p)
        rank=rank if isinstance(rank,int) and not isinstance(rank,bool) and rank>0 and label!=1 else None
        horses.append({"number":n,"name":r["name"],"actual_rank":rank,
                       "incident":p.get("incident"),"dq_label":label,"dq_probability":dq[str(n)],
                       "winner_probability":p4[n],"v3_probability":p3[n],
                       "winner_probability_order":win_order.index(n)+1,
                       "greedy_top5_position":ordered.index(n)+1 if n in ordered else None,
                       "unordered_top5_selected":n in saved["top5"]["numbers"],
                       "position_probabilities":marg[:,i].tolist(),
                       "top5_probability":float(marg[:,i].sum()),
                       "missing_feature_indices":[j for j,v in enumerate(r["features"]) if v is None],
                       "frozen_features":r["features"]})
    return {"race_id":saved["race_id"],"real_top5":truth,"greedy_top5":ordered,
            "unordered_top5":saved["top5"]["numbers"],"actual_winner":real_winner,
            "v4_favorite":win_order[0],"v3_favorite":max(nums,key=lambda n:(p3[n],-n)),
            "winner_probability_order":win_order.index(real_winner)+1,
            "winner_logit_gap_actual_minus_favorite":float(raw[wi]-raw[fi]),
            "winner_group_logit_gap":group,"winner_feature_logit_gap":((x[wi]-x[fi])*weights).tolist(),
            "winner_raw_neutralizations":ablations,
            "winner_pipeline":{name:{"favorite":nums[int(np.argmax(p))],"actual_winner_probability":float(p[wi]),
                                      "actual_winner_rank":int(1+sum(v>p[wi] for v in p))}
                               for name,p in [("raw_47",base),("context",context),("final_dq",final_p)]},
            "positions":position,"horses":horses,
            "unresolved_history":unresolved,
            "replayed_original":True}

def run():
    report=read(SOURCE)
    by_id={r["race_id"]:r for r in report["scored"]}
    selected=[by_id[rid] for rid in INITIAL_RACES]
    if len(selected)!=49: raise ValueError("Initial cohort expected exactly 49 verified races")
    if len({r["race_id"] for r in selected})!=49: raise ValueError("Duplicate initial race")
    objects,_=frozen(); hist=History(); cache={}; results=[]; errors=[]
    for item in selected:
        try:
            day=item["race_id"][:10]
            if day not in cache: cache[day]=hist.day(day)
            results.append(diagnose(Path(item["source"]),cache[day],objects))
        except Exception as e:
            errors.append({"race_id":item["race_id"],"error":repr(e)})
            print(item["race_id"],repr(e),flush=True)
    missed=[r for r in results if r["actual_winner"]!=r["v4_favorite"]]
    gaps=Counter(r["winner_probability_order"] for r in results)
    top5_misses=Counter()
    for r in results:
        for h in r["horses"]:
            if h["unordered_top5_selected"] and h["actual_rank"] not in (1,2,3,4,5):
                top5_misses["dq" if h["dq_label"]==1 else "other_or_unknown"]+=1
    summary={"version":"v4_error_analysis_initial49_v1","research_only":True,
             "model_modified":False,"requested":49,"analyzed":len(results),"errors":errors,
             "winner_rank_distribution":dict(sorted(gaps.items())),
             "winner_missed":len(missed),
             "ordered_position_hits":{str(j+1):sum(r["positions"][j]["exact_match"] for r in results) for j in range(5)},
             "position_true_prefix_neutralization_mean_loss_delta":{str(j+1):{k:mean(r["positions"][j]["true_prefix_neutralization_logloss_delta"][k] for r in results) for k in GROUPS} for j in range(5)} if results else {},
             "position_true_prefix_group_gap_mean":{str(j+1):{k:mean(r["positions"][j]["true_prefix_group_logit_gap"][k] for r in results) for k in GROUPS} for j in range(5)} if results else {},
             "top5_missed_selected_horses":dict(top5_misses),
             "winner_missed_group_gap_mean":{k:mean(r["winner_group_logit_gap"][k] for r in missed) for k in GROUPS} if missed else {},
             "winner_raw_neutralization_mean_loss_delta":{k:mean(r["winner_raw_neutralizations"][k]["raw_winner_log_loss_delta"] for r in results) for k in GROUPS} if results else {},
             "winner_pipeline_hits":{k:sum(r["winner_pipeline"][k]["favorite"]==r["actual_winner"] for r in results) for k in ("raw_47","context","final_dq")},
             "limitations":["Explanations are model-score mechanisms, not causes of race outcomes.",
                            "Conditional diagnostics use the true preceding finishers only after the race.",
                            "Greedy order is a reconstructed diagnostic, not the archived unordered selection.",
                            "Group neutralizations affect the frozen base score only; no refitting or validation of a correction.",
                            "DQ labels and unknown ranks are kept distinct; no fabricated arrival.",
                            "Market correction absent in the original scientific cohort.",
                            "49 races are exploratory, not an independent test of future corrections."]}
    dump(OUT/"initial49_summary.json",summary)
    dump(OUT/"initial49_races.json",results)
    print(json.dumps(summary,indent=2),flush=True)
    if errors: raise SystemExit(1)

if __name__=="__main__":
    run()
