"""Research-only individual feature and position diagnostics on the original 49.
Never edits production, scientific captures, or existing frozen protocols.
"""
from collections import defaultdict
from statistics import mean
import numpy as np
from scripts.analyze_v4_errors import OUT, SOURCE, INITIAL_RACES, read, softmax
from scripts.analyze_v4_opposition import prepare, summarize, ranking_metrics
from scripts.pfi_prototype import decision, MIN_TRAIN, MIN_DAYS
from scripts.pfi_multi_research import ACTIONS
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.pilot import FEATURES
from turf_lab.connections import BLOCK_NAMES
from turf_lab.opposition import NAMES
from turf_lab.stage_ranking import greedy, strengths
from turf_lab.evidence import dump

DEST=OUT/"individual47"
LABELS=list(FEATURES)+list(NAMES)+sum([list(BLOCK_NAMES[k]) for k in ("driver","trainer","equipment")],[])+[
    "age","age_squared","male","female","gelding","tandem_residual","tandem_log_classified",
    "tandem_dq_rate","tandem_log_known","dq20_shrunk_rate","dq20_coverage","dq20_last_fault",
    "dq20_trailing_faults","corrected_speed","prior_gains_relative","relative_class","weighted_form","data_reliability"]
LEVELS=(0.,.25,.5,.75,1.)

def stage_losses(stage,truth):
    keep=list(range(stage.shape[1])); loss=[]
    for j,i in enumerate(truth):
        prob=softmax(stage[j,keep])
        loss.append(-np.log(max(1e-300,prob[keep.index(i)])))
        keep.remove(i)
    return np.array(loss)

def score_p(p,i):
    return {"logloss":float(-np.log(max(1e-300,p[i]))),
            "brier":float(np.sum((p-np.eye(len(p))[i])**2)),
            "top1":int(np.argmax(p)==i)}

def aggregate(rows):
    return {k:float(mean(r[k] for r in rows)) for k in rows[0]}

def run():
    assert len(LABELS)==47 and len(set(LABELS))==47
    races=read(OUT/"initial49_races.json")
    if len(races)!=49 or set(r["race_id"] for r in races)!=set(INITIAL_RACES):raise ValueError("Invalid sample")
    sources={r["race_id"]:r["source"] for r in read(SOURCE)["scored"]}
    objects,_=frozen();activation,bundle,_=activated()
    win=defaultdict(list); pos=defaultdict(list); details=[]; distributions=defaultdict(list)
    for race in races:
        ev,base,x,ww,rx,rw,nums,truth=prepare(race,sources[race["race_id"]],objects,activation,bundle)
        stage=rw@rx.T; loss=stage_losses(stage,truth)
        if not np.allclose(loss,base["position_conditional_losses"],atol=1e-10):raise ValueError("Stage reconstruction mismatch")
        rec={"race_id":race["race_id"],"baseline":base,"variables":{}}
        for i,name in enumerate(LABELS):
            values=[h["frozen_features"][i] for h in race["horses"]]
            distributions[i].extend(values)
            contribution=rw[:,[i,i+47]]@rx[:,[i,i+47]].T
            entry={}
            for level in LEVELS:
                # The full final winner pipeline and full ranking are reconstructed by prepare.
                m,_,_,_=ev({i:level})
                altered=stage+(level-1)*contribution
                delta=stage_losses(altered,truth)-loss
                key=(i,level)
                win[key].append({k:m[k] for k in ("winner_logloss","winner_brier","winner_top1","top5_overlap","top5_exact","ordered_logloss")})
                pos[key].append(delta.tolist())
                entry[str(level)]={"winner_logloss_delta":m["winner_logloss"]-base["winner_logloss"],
                                   "ordered_logloss_delta":m["ordered_logloss"]-base["ordered_logloss"],
                                   "conditional_position_deltas":delta.tolist(),
                                   "top5_overlap_delta":m["top5_overlap"]-base["top5_overlap"]}
            rec["variables"][name]=entry
        details.append(rec)
    report=[]
    for i,name in enumerate(LABELS):
        vals=distributions[i];known=[v for v in vals if v is not None]
        item={"index":i,"name":name,"known":len(known),"missing":len(vals)-len(known),
              "mean":float(mean(known)) if known else None,"sd":float(np.std(known)) if known else None,
              "levels":{}}
        for level in LEVELS:
            key=(i,level);m=aggregate(win[key])
            delta=np.array(pos[key]);changes=[r["variables"][name][str(level)]["winner_logloss_delta"] for r in details]
            item["levels"][str(level)]={**m,"mean_conditional_position_delta":delta.mean(axis=0).tolist(),
                "winner_improved":sum(v<-1e-10 for v in changes),"winner_degraded":sum(v>1e-10 for v in changes),
                "mean_winner_delta":float(mean(changes))}
        report.append(item)
    dump(DEST/"summary.json",{"races":49,"research_only":True,"model_modified":False,"variables":report,
        "baseline":summarize([r["baseline"] for r in details]),
        "limitations":["All perturbations on previously inspected 49 races. No independent improvement established.",
        "Five position losses condition on observed preceding finishers only for evaluation, not prestart forecasting.",
        "Ablation removes value and missing indicator together, not a retrained feature extractor.",
        "Multiple comparisons require later validation; no automatic promotion."]})
    dump(DEST/"races.json",details)
    print("Individual feature grid complete",len(report),len(details),flush=True)

if __name__=="__main__":run()
