"""Research-only expanded PFI memory, fixed chronology and independent shadow forecasts.
No production model, original cohort or earlier PFI protocol changes.
"""
import gc
import hashlib
import json
import math
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo
import numpy as np
from turf_lab.pilot import active,vector
from turf_lab.v4_multifeature_inference import frozen,enhanced_frame
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import predict_dq,apply_context
from turf_lab.stage_ranking import strengths
from turf_lab.history_sync import History
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_opposition import scales,summarize,paired_interval
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.pfi_prototype import fingerprint
from scripts.pfi_multi_research import ACTIONS
from scripts.score_v4_integrated_prospective import confirm,ROOT
from scripts.score_history_repair_prospective import verified_top5
import scripts.v4_q4_historical_control as q4
import scripts.v4_contextual_elo as ce

DEST=OUT/"pfi_historical_memory"
START="2026-01-01"
SPLIT="2026-07-01"
SECOND="2026-10-01"
CUTOFF="2026-12-05"
OBJECTIVES={"winner":"winner_logloss","rank":"ordered_logloss"}
THRESHOLDS={"winner":.02,"rank":.1}
POLICIES=("unchanged","static","linear","pfi")
ALTS=tuple(a for a in ACTIONS if a!="unchanged")
PROTOCOL={"version":"pfi_historical_memory_1","memory_period":[START,"2026-06-30"],
 "historical_checks":[[SPLIT,"2026-09-30"],[SECOND,"2026-11-21"]],
 "future_cutoff_paris":CUTOFF,"actions":ACTIONS,"objectives":OBJECTIVES,
 "thresholds":THRESHOLDS,"ridge":10.,"neighbors":32,"local_shrinkage":10.,
 "distance_limit":2.,"no_future_refitting":True,"no_automatic_promotion":True,
 "training_rule":"V4 fixed; PFI memory uses 2026 H1 only, after V4 fitting years; older archives used for feature reconstruction only",
 "capture":"separate timestamped prestart shadow evidence from verified original 47-feature inputs, no results accessible to selection",
 "limitations":["Historical 2026 periods previously studied; both historical checks exploratory.",
 "Archive-only history may differ from original live inputs; historical dates do not prove publication timestamps.",
 "Interventions modify existing winner/ranking coefficients, not the DQ model; no causal explanation.",
 "Fixed action library, regularization and thresholds selected before this execution but informed by earlier work.",
 "Future shadow coverage may be smaller than original cohort; never reconstruct missed forecasts after departure.",
 "No odds, stakes or profitability inference."]}

def normalized(obj):
    return json.loads(json.dumps(obj))

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def extra(horses):
    raw=[h["frozen_features"] for h in horses]
    def sd(i):
        v=[f[i] for f in raw if f[i] is not None]
        return float(np.std(v)) if v else 0.
    return [mean(sum(v is None for v in f)/47. for f in raw),
            sd(45),sd(43),sd(44),sd(46),
            float(np.std([h["dq_probability"] for h in horses]))]

def forecast(row,objects,activation,bundle):
    hs=active(row);nums=[h["number"] for h in hs]
    if len(nums)<5 or len(set(nums))!=len(nums):raise ValueError("Invalid active field")
    win=objects["winner"];rank=objects["ranking"]
    x=np.asarray([vector(h["features"],win["model"]["transform"]) for h in hs])
    rx=np.asarray([vector(h["features"],{"mean":rank["mean"],"scale":rank["scale"]}) for h in hs])
    ww=np.asarray(win["model"]["weights"])/win["temperature"]
    rw=np.asarray(rank["coefficients"])/np.asarray(rank["temperatures"])[:,None]
    dq=predict_dq([row],bundle["disqualification"])[row["race_id"]]
    h=[{"frozen_features":s["features"],"dq_probability":dq[n]} for s,n in zip(hs,nums)]
    result={};fp={};base=None
    for name,mapping in ACTIONS.items():
        mask=scales(mapping)
        p0=dict(zip(nums,softmax(x@(ww*mask)).tolist()))
        p,_=apply_context(p0,row["venue"],row["start_type"],row["distance_m"],bundle["race_context"])
        p=residual_dq(p,dq,activation["coefficient"])
        p=np.array([p[n] for n in nums],float)
        stage=(rw*mask)@rx.T
        best,_=joint_best(strengths(stage,[1]*5),bundle["quinte"]["shortlist_limit"])
        if not np.isfinite(p).all() or not math.isclose(float(p.sum()),1.,abs_tol=1e-9):raise ValueError("Invalid probabilities")
        result[name]={"p":p.tolist(),"stage":stage.tolist(),"top5":[nums[i] for i in best]}
        if name=="unchanged":base=p
        else:
            f=fingerprint(h,base,p)+extra(h)
            if not np.isfinite(f).all():raise ValueError("Invalid fingerprint")
            fp[name]=f
    return {"numbers":nums,"predictions":result,"fingerprints":fp}

def entry(rid,pred,truth):
    return {"race_id":rid,"fingerprints":pred["fingerprints"],"metrics":ce.metrics(pred,truth)}

def fit(memory):
    if len(memory)<100 or any(r["race_id"][:10]>=SPLIT or r["race_id"][:10]<START for r in memory):
        raise ValueError("Invalid locked memory dates or size")
    models={}
    for name in ALTS:
        x=np.asarray([r["fingerprints"][name] for r in memory],float)
        mu=x.mean(axis=0);sd=np.where(x.std(axis=0)>1e-8,x.std(axis=0),1.)
        z=(x-mu)/sd
        y=np.asarray([[r["metrics"]["unchanged"][metric]-r["metrics"][name][metric] for metric in OBJECTIVES.values()] for r in memory])
        y0=y.mean(axis=0)
        beta=np.linalg.solve(z.T@z+10.*np.eye(z.shape[1]),z.T@(y-y0))
        models[name]=(mu,sd,z,y0,beta,y-y0-z@beta)
    return models

def choose(models,fp):
    """No outcome, date label or true rank is accepted by the decision function."""
    gains={};static={}
    for name,(mu,sd,z,y0,beta,residual) in models.items():
        x=(np.asarray(fp[name],float)-mu)/sd
        d=np.sqrt(np.mean((z-x)**2,axis=1));ids=np.argsort(d,kind="stable")[:32]
        w=np.exp(-np.minimum(d[ids],20.))
        linear=y0+x@beta
        local=linear+(w@residual[ids])/(w.sum()+10.)
        gains[name]={"linear":linear.tolist(),"pfi":local.tolist(),"support":bool(d[ids[0]]<=2.),"distance":float(d[ids[0]])}
        static[name]=y0.tolist()
    result={}
    for i,objective in enumerate(OBJECTIVES):
        threshold=THRESHOLDS[objective]
        best=max(static,key=lambda n:static[n][i])
        decisions={"unchanged":"unchanged","static":best if static[best][i]>0 else "unchanged"}
        for policy in ("linear","pfi"):
            eligible=[n for n in gains if gains[n]["support"] and gains[n][policy][i]>threshold]
            decisions[policy]=max(eligible,key=lambda n:gains[n][policy][i]) if eligible else "unchanged"
        result[objective]=decisions
    return result

def report(rows):
    if not rows:return None
    result={"races":len(rows),"static_actions":{n:summarize([r["metrics"][n] for r in rows]) for n in ACTIONS},"policies":{}}
    for objective,metric in OBJECTIVES.items():
        policies={}
        for policy in POLICIES:
            names=[r["decisions"][objective][policy] for r in rows]
            pairs=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["metrics"]["unchanged"][metric]},
                    "candidate":{"winner_logloss":r["metrics"][n][metric]}} for r,n in zip(rows,names)]
            score=summarize([r["metrics"][n] for r,n in zip(rows,names)])
            score["primary_delta"]=mean(p["candidate"]["winner_logloss"]-p["baseline"]["winner_logloss"] for p in pairs)
            score["day_bootstrap_95"]=paired_interval(pairs)
            score["actions"]=dict(Counter(names))
            policies[policy]=score
        result["policies"][objective]=policies
    return result

def historical():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction"
    records,targets=q4.load()
    q4_ids=set(targets)
    for r in records:
        if START<=r["date"]<SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    q4.START=START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    result=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];pred=forecast(row,objects,activation,bundle)
        result.append(entry(rid,pred,targets[rid]))
        if (i+1)%500==0:print("PFI historical races",i+1,flush=True)
    memory=[r for r in result if r["race_id"][:10]<SPLIT]
    check1=[r for r in result if SPLIT<=r["race_id"][:10]<SECOND]
    check2=[r for r in result if r["race_id"] in q4_ids]
    expected=read(OUT/"specialization"/"summary.json")
    for rs,ref in [(memory,expected["discovery"]["groups"]["all"]["baseline"]["winner_logloss"]),(check1,expected["check"]["groups"]["all"]["baseline"]["winner_logloss"]),(check2,read(OUT/"q4_historical_control"/"summary.json")["results"]["metrics"]["baseline"]["winner_logloss"])]:
        if not math.isclose(mean(r["metrics"]["unchanged"]["winner_logloss"] for r in rs),ref,abs_tol=1e-8):raise ValueError("Historical baseline differs from previous controls")
    models=fit(memory)
    for r in check1+check2:r["decisions"]=choose(models,r["fingerprints"])
    dump(DEST/"memory.json",memory)
    dump(DEST/"historical_checks.json",check1+check2)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"memory_size":len(memory),"evaluated":len(result),
        "memory_sha256":sha(DEST/"memory.json"),"script_sha256":sha(__file__),
        "check_july_september":report(check1),"check_october_november":report(check2),
        "model_modified":False,"promotion_allowed":False})
    print("PFI fixed memory and historical checks complete",len(memory),len(check1),len(check2),flush=True)

def locked():
    s=read(DEST/"summary.json")
    if s["protocol"]!=normalized(PROTOCOL) or s["memory_sha256"]!=sha(DEST/"memory.json") or s["script_sha256"]!=sha(__file__):
        raise ValueError("Frozen PFI protocol, code or memory changed")
    memory=read(DEST/"memory.json")
    if len(memory)!=s["memory_size"]:raise ValueError("Memory count changed")
    return s,fit(memory)

def stamp(s):return datetime.fromisoformat(s)

def original_forecast(path,objects,activation,bundle):
    saved,pred,p4,_=confirm(path)
    generated=stamp(saved["generated_at"])
    runners,_,_,_,_=enhanced_frame(pred,read(path.parent/"history_repair_shadow_v1_1.json"),
        read(path.parent/"v4_speed_context.json"),read(path.parent/"v4_aux_context.json"),path.parent/"prediction.json",generated)
    row={**pred["target_snapshot"],"runners":runners}
    p=forecast(row,objects,activation,bundle);base=p["predictions"]["unchanged"]
    if not np.allclose(base["p"],[p4[n] for n in p["numbers"]],rtol=0,atol=1e-9):raise ValueError("Original winner mismatch")
    if set(base["top5"])!=set(saved["top5"]["numbers"]):raise ValueError("Original ranking mismatch")
    return saved,pred,p

def capture():
    now=datetime.now(timezone.utc);day=now.astimezone(ZoneInfo("Europe/Paris")).date().isoformat()
    if day<CUTOFF:return
    s,models=locked()
    objects,_=frozen();activation,bundle,_=activated()
    status={"date":day,"saved":[],"skipped":[]}
    for path in sorted((ROOT/day).glob("*/v4_integrated.json")):
        original=read(path.parent/"prediction.json");rid=original["race_id"];start=stamp(original["scheduled_start"])
        dest=DEST/"prestart"/(rid+".json")
        if dest.exists() or start<=datetime.now(timezone.utc):continue
        try:
            saved,pred,p=original_forecast(path,objects,activation,bundle)
            decisions=choose(models,p["fingerprints"])
            generated=datetime.now(timezone.utc)
            if not stamp(saved["generated_at"])<=generated<start:raise ValueError("Calculation missed departure")
            dump(dest,{"race_id":rid,"generated_at":generated.isoformat(),"scheduled_start":start.isoformat(),
                 "original_source":str(path),"original_sha256":sha(path),"memory_sha256":s["memory_sha256"],
                 "script_sha256":s["script_sha256"],"forecast":p,"decisions":decisions,"research_only":True})
            status["saved"].append(rid)
        except Exception as e:status["skipped"].append({"race_id":rid,"error":str(e)})
    dump(DEST/"capture_status.json",status)

def score():
    s,models=locked()
    history=History();cache={};scored=[];pending=[];errors=[]
    paths=sorted((DEST/"prestart").glob("*.json"))
    for path in paths:
        r=read(path);rid=r["race_id"];day=rid[:10]
        try:
            source=Path(r["original_source"])
            if sha(source)!=r["original_sha256"] or r["memory_sha256"]!=s["memory_sha256"] or r["script_sha256"]!=s["script_sha256"]:raise ValueError("Source changed")
            saved,pred,_,_=confirm(source)
            if day<CUTOFF or not stamp(saved["generated_at"])<=stamp(r["generated_at"])<stamp(pred["scheduled_start"]):raise ValueError("Invalid prestart timestamp")
            if choose(models,r["forecast"]["fingerprints"])!=r["decisions"]:raise ValueError("Decision mismatch")
            if day not in cache:cache[day]=history.day(day)
            truth,status=verified_top5(cache[day],pred,r["generated_at"])
            if status!="VERIFIED_OFFICIAL":pending.append({"race_id":rid,"status":status});continue
            scored.append({**entry(rid,r["forecast"],truth),"decisions":r["decisions"]})
        except Exception as e:errors.append({"race_id":rid,"error":str(e)})
    dump(DEST/"future_summary.json",{"protocol":PROTOCOL,"captured":len(paths),"verified":len(scored),"pending":pending,
         "errors":errors,"results":report(scored),"promotion_allowed":False})
    if errors:raise SystemExit(1)

if __name__=="__main__":
    import sys
    {"historical":historical,"capture":capture,"score":score}[sys.argv[1] if len(sys.argv)>1 else "historical"]()
