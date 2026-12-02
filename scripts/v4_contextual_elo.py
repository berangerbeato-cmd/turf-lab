"""Research-only contextual Elo. No modification of the frozen V4 or cohort.

Chronological global Elo plus horse-specific residual Elo for each race context.
Historical Q4 is exploratory; separate original PRESTART shadow forecasts are
saved only when the calculation actually finishes before departure.
"""
import gc
import hashlib
import json
import math
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta,timezone
from itertools import groupby
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo
import numpy as np
from turf_lab.history_sync import History
from turf_lab.month_history import identity
from turf_lab.pilot import vector,active
from turf_lab.v4_multifeature_inference import frozen,enhanced_frame
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import predict_dq,apply_context
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,SOURCE,read,softmax
from scripts.analyze_v4_opposition import paired_interval,summarize
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.v4_simplification_research import apply_value
from scripts.v4_elo_chronology_audit import classified
from scripts.score_v4_integrated_prospective import confirm
from scripts.score_history_repair_prospective import verified_top5
import scripts.v4_q4_historical_control as q4

DEST=OUT/"contextual_elo"
Q4_ORIGINAL=q4.DEST
CAPTURES=Path("reports/history_repair_shadow_v1/prospective_forecasts")
CUTOFF="2026-12-04"
TARGET=151
CORE=("distance","departure","venue")
AXES=CORE+("surface","going","direction")
NAMES=("baseline",)+AXES+("core_combined","all_combined")
PROTOCOL={"version":"contextual_elo_1","cutoff_paris":CUTOFF,"target_verified":TARGET,
 "axes":AXES,"candidates":NAMES,"primary":"core_combined","primary_endpoint":"paired winner logloss",
 "distance_buckets_m":[2200,2900],"k":32,"scale":400,"context_support_prior":5,
 "global":"unchanged continuous pairwise Elo",
 "context":"per-horse residual rating learned from pairwise results in explicitly known contexts, using global rating plus unshrunk residual in expected score",
 "inference":"global plus residual times n/(n+5); combined averages known race axes, zero contribution for unseen horse/context; missing contexts never guessed",
 "source_fields":{"surface":["typePiste","naturePiste","surface"],"going":["etatPiste","etatTerrain","terrain"],"direction":["corde"]},
 "source":"explicit course fields only; unknown departure remains unknown",
 "same_day_isolation":True,"no_future_refitting":True,"no_automatic_promotion":True,
 "prospective":"separately archived predictions only before original scheduled start; strict original field and official outcome verification; no replacement",
 "limitations":["Q4 historical comparison is exploratory and already inspected.",
 "Historical target declarations may be retrospective; prospective candidates use original prestart snapshot.",
 "Only Elo input to winner/ranker changes; existing DQ/context and dependent trainer/driver residuals stay frozen.",
 "Surface and condition may be sparse; no venue-based imputation.",
 "Shadow sample may be smaller than scientific cohort because late processing cannot be recovered.",
 "No betting or profitability inference."]}

def stamp(s):return datetime.fromisoformat(s)
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def scalar(x):
    if not isinstance(x,str):return None
    s=" ".join(x.upper().strip().split())
    if not s or s in {"UNKNOWN","INCONNU","NON_PRECISE","NON PRECISE","NON RENSEIGNE","NON RENSEIGNEE","N/A","-","NULL"}:return None
    return s
def first(course,fields):
    for k in fields:
        s=scalar(course.get(k))
        if s:return s
    return None

def contexts(record):
    course=record.get("course") or {}
    dist=record.get("distance_m")
    return {"distance":("SHORT" if dist<2200 else "MIDDLE" if dist<2900 else "LONG") if isinstance(dist,(int,float)) and dist>0 else None,
            "departure":scalar(record.get("start_type")),"venue":scalar(record.get("venue")),
            **{axis:first(course,fields) for axis,fields in PROTOCOL["source_fields"].items()}}

def context_map(records):
    return {r["race_id"]:contexts(r) for r in records}

def center(v):
    a=np.asarray(v,float);return a-a.mean()

def expected(v):
    v=np.asarray(v,float)
    return 1/(1+10**((v[None,:]-v[:,None])/400.))

def residual_snapshot(records,target_ids,ctx):
    """Emit all target inputs before day outcomes, then apply daily updates."""
    rating=defaultdict(float);local=defaultdict(float);counts=Counter();out={}
    for day,group in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        dg=defaultdict(float);dl=defaultdict(float);dc=Counter()
        for race in group:
            rid=race["race_id"];keys=ctx[rid]
            ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps]
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate runner")
            g=np.array([rating[h] for h in ids],float)
            local_keys={a:[(h,a,keys[a]) for h in ids] for a in AXES if keys[a] is not None}
            raw={a:np.array([local[k] for k in ks]) for a,ks in local_keys.items()}
            support={a:np.array([counts[k] for k in ks],float) for a,ks in local_keys.items()}
            correction={a:raw[a]*support[a]/(support[a]+5.) for a in raw}
            if rid in target_ids:
                if not ps:raise ValueError("Empty target")
                zero=np.zeros(len(ids))
                values={"baseline":center(g)/400.}
                for a in AXES:values[a]=center(g+correction.get(a,zero))/400.
                for label,axes in (("core_combined",CORE),("all_combined",AXES)):
                    known=[correction[a] for a in axes if a in correction]
                    values[label]=center(g+(np.mean(known,axis=0) if known else zero))/400.
                out[rid]={"numbers":nums,"identities":ids,"context":keys,
                    "ratings":{n:v.tolist() for n,v in values.items()},
                    "support":{a:support.get(a,zero).astype(int).tolist() for a in AXES}}
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            ranks=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(ranks[:,None]<ranks[None,:]).astype(float)+.5*(ranks[:,None]==ranks[None,:])
            norm=max(1,len(take)-1)
            update=32.*(actual-expected(g[take])).sum(axis=1)/norm
            for i,v in zip(take,update):dg[ids[i]]+=float(v)
            for a,ks in local_keys.items():
                upd=32.*(actual-expected((g+raw[a])[take])).sum(axis=1)/norm
                for i,v in zip(take,upd):dl[ks[i]]+=float(v);dc[ks[i]]+=1
        for h,v in dg.items():rating[h]+=v
        for k,v in dl.items():local[k]+=v
        counts.update(dc)
    if set(out)!=set(target_ids):raise ValueError("Missing context targets")
    return out

def predict(row,snapshot,objects,activation,bundle):
    hs=active(row);nums=[h["number"] for h in hs];idx=[snapshot["numbers"].index(n) for n in nums]
    if set(nums)!=set(snapshot["numbers"]) or any(h["horse_id"]!=snapshot["identities"][i] for h,i in zip(hs,idx)):
        raise ValueError("Context snapshot runner identity mismatch")
    original=np.array([h["features"][5] for h in hs])
    reference=np.array(snapshot["ratings"]["baseline"])[idx]
    if not np.allclose(original,reference,rtol=0,atol=1e-8):raise ValueError("Global Elo differs from frozen original")
    win=objects["winner"];rank=objects["ranking"];tr=win["model"]["transform"]
    x=np.asarray([vector(h["features"],tr) for h in hs])
    rx=np.asarray([vector(h["features"],{"mean":rank["mean"],"scale":rank["scale"]}) for h in hs])
    ww=np.asarray(win["model"]["weights"])/win["temperature"]
    rw=np.asarray(rank["coefficients"])/np.asarray(rank["temperatures"])[:,None]
    dq=predict_dq([row],bundle["disqualification"])[row["race_id"]]
    result={}
    for name in NAMES:
        v=np.asarray(snapshot["ratings"][name])[idx]
        xx=x if name=="baseline" else apply_value(x,v,tr["mean"],tr["scale"])
        rr=rx if name=="baseline" else apply_value(rx,v,rank["mean"],rank["scale"])
        base=dict(zip(nums,softmax(xx@ww).tolist()))
        p,_=apply_context(base,row["venue"],row["start_type"],row["distance_m"],bundle["race_context"])
        p=residual_dq(p,dq,activation["coefficient"])
        stage=rw@rr.T;w=strengths(stage,[1]*5)
        best,_=joint_best(w,bundle["quinte"]["shortlist_limit"])
        if not math.isclose(sum(p.values()),1.,abs_tol=1e-9):raise ValueError("Invalid probability")
        result[name]={"p":[p[n] for n in nums],"stage":stage.tolist(),"top5":[nums[i] for i in best]}
    return {"numbers":nums,"predictions":result,"context":snapshot["context"],
            "support":snapshot["support"]}

def metrics(prediction,truth):
    nums=prediction["numbers"];idx=[nums.index(n) for n in truth];i=idx[0]
    result={}
    for name,pred in prediction["predictions"].items():
        p=np.asarray(pred["p"]);stage=np.asarray(pred["stage"])
        keep=list(range(len(nums)));loss=[]
        for j,k in enumerate(idx):
            q=softmax(stage[j,keep]);loss.append(-math.log(max(1e-300,float(q[keep.index(k)]))));keep.remove(k)
        result[name]={"winner_logloss":-math.log(max(1e-300,float(p[i]))),
            "winner_brier":float(sum((v-int(j==i))**2 for j,v in enumerate(p))),
            "winner_top1":int(nums[int(np.argmax(p))]==truth[0]),
            "top5_overlap":len(set(pred["top5"])&set(truth)),"top5_exact":int(set(pred["top5"])==set(truth)),
            "ordered_logloss":sum(loss),"position_conditional_losses":loss}
    return result

def summarize_rows(rows):
    if not rows:return None
    report={}
    for name in NAMES:
        pair=[{"race_id":r["race_id"],"baseline":r["metrics"]["baseline"],"candidate":r["metrics"][name]} for r in rows]
        m=summarize([r["candidate"] for r in pair])
        m["delta"]=mean(r["candidate"]["winner_logloss"]-r["baseline"]["winner_logloss"] for r in pair)
        m["day_bootstrap_95"]=paired_interval(pair)
        report[name]=m
    return report

def coverage(rows):
    return {a:{"known_races":sum(r["context"][a] is not None for r in rows),
               "supported_runner_rows":sum(sum(n>0 for n in r["support"][a]) for r in rows),
               "runner_rows":sum(len(r["support"][a]) for r in rows),
               "values":dict(Counter(r["context"][a] or "MISSING" for r in rows))} for a in AXES}

def historical():
    if (DEST/"historical_summary.json").exists():return
    ctx={};original_compact=q4.compact
    def compact(record):
        ctx[record["race_id"]]=contexts(record)
        return original_compact(record)
    q4.DEST=DEST/"reconstruction";q4.compact=compact
    try:records,targets=q4.load()
    finally:q4.compact=original_compact
    previous=read(Q4_ORIGINAL/"source_manifest.json")
    now=read(q4.DEST/"source_manifest.json")
    if previous["source_digest"]!=now["source_digest"] or set(previous["target_ids"])!=set(targets):
        raise ValueError("Historical control sources changed")
    snapshots=residual_snapshot(records,targets,ctx)
    print("Historical contextual ratings",len(snapshots),flush=True)
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    scored=[]
    for row in rows:
        rid=row["race_id"];p=predict(row,snapshots[rid],objects,activation,bundle)
        scored.append({"race_id":rid,"context":p["context"],"support":p["support"],"metrics":metrics(p,targets[rid])})
    report=summarize_rows(scored)
    expected_base=read(Q4_ORIGINAL/"summary.json")["results"]["metrics"]["baseline"]["winner_logloss"]
    if not math.isclose(report["baseline"]["winner_logloss"],expected_base,abs_tol=1e-9):raise ValueError("Historical baseline mismatch")
    segments={}
    for a in AXES:
        groups=defaultdict(list)
        for r in scored:groups[r["context"][a] or "MISSING"].append(r)
        segments[a]={k:{"races":len(v),"baseline_logloss":mean(r["metrics"]["baseline"]["winner_logloss"] for r in v),
                         "axis_delta":mean(r["metrics"][a]["winner_logloss"]-r["metrics"]["baseline"]["winner_logloss"] for r in v),
                         "combined_delta":mean(r["metrics"]["core_combined"]["winner_logloss"]-r["metrics"]["baseline"]["winner_logloss"] for r in v)}
                     for k,v in groups.items() if len(v)>=30}
    dump(DEST/"historical_rows.json",scored)
    dump(DEST/"historical_summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"metrics":report,"coverage":coverage(scored),
        "segments_minimum_30":segments,"research_only":True,"promotion_allowed":False})
    print("Historical contextual Elo complete",len(scored),flush=True)

def prior_history(day):
    from turf_lab.history_sync import START
    hist=History();policy=read("config/full_history_protocol.json")
    current=START;records=[];ctx={}
    while current<date.fromisoformat(day):
        d=current.isoformat();current+=timedelta(days=1)
        if d[:7] in policy["excluded_months"]:continue
        state=hist.day(d)
        for r in state["records"]:
            if r["race_id"] in policy["excluded_races"] or sum(p.get("ordreArrivee")==1 for p in r["participants"])!=1:continue
            ctx[r["race_id"]]=contexts(r);records.append(q4.compact(r))
    if not records:raise ValueError("No previous history")
    return records,ctx

def capture():
    now=datetime.now(timezone.utc);day=now.astimezone(ZoneInfo("Europe/Paris")).date().isoformat()
    if day<CUTOFF:return
    if not (DEST/"historical_summary.json").exists():raise ValueError("Frozen experiment report not available")
    if read(DEST/"historical_summary.json")["protocol"]!=json.loads(json.dumps(PROTOCOL)):raise ValueError("Protocol changed")
    output=DEST/"prestart";output.mkdir(parents=True,exist_ok=True)
    paths=[]
    for p in sorted((CAPTURES/day).glob("*/v4_integrated.json")):
        saved=read(p);rid=saved["race_id"];dest=output/(rid+".json")
        original=read(p.parent/"prediction.json");start=stamp(original["scheduled_start"])
        if not dest.exists() and start>now:paths.append((p,original,start,dest))
    status={"date":day,"eligible_before_calculation":len(paths),"saved":[],"skipped":[]}
    if not paths:
        dump(DEST/"capture_status.json",status);return
    records,ctx=prior_history(day)
    hhash=hashlib.sha256(json.dumps(records,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    targets={original["race_id"]:original["target_snapshot"] for _,original,_,_ in paths}
    for rid,t in targets.items():
        if t["date"]!=day or any(p.get("ordreArrivee") not in (None,"",[]) for p in t["participants"]):
            raise ValueError("Unexpected target outcome")
        ctx[rid]=contexts(t)
    snaps=residual_snapshot(records+list(targets.values()),targets,ctx);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    for path,original,start,dest in paths:
        rid=original["race_id"]
        try:
            if datetime.now(timezone.utc)>=start:raise ValueError("Too late; no shadow forecast")
            saved,pred,p4,_=confirm(path)
            stamp0=stamp(saved["generated_at"])
            repair=read(path.parent/"history_repair_shadow_v1_1.json")
            speed=read(path.parent/"v4_speed_context.json");aux=read(path.parent/"v4_aux_context.json")
            runners,_,_,_,_=enhanced_frame(pred,repair,speed,aux,path.parent/"prediction.json",stamp0)
            row={**pred["target_snapshot"],"runners":runners}
            p=predict(row,snaps[rid],objects,activation,bundle)
            base=p["predictions"]["baseline"]
            if not np.allclose(base["p"],[p4[n] for n in p["numbers"]],rtol=0,atol=1e-9):raise ValueError("Original winner mismatch")
            if set(base["top5"])!=set(saved["top5"]["numbers"]):raise ValueError("Original ranking mismatch")
            generated=datetime.now(timezone.utc)
            if not stamp0<=generated<start:raise ValueError("Calculation missed departure")
            dump(dest,{"race_id":rid,"protocol":PROTOCOL,"generated_at":generated.isoformat(),"scheduled_start":start.isoformat(),
                       "original_source":str(path),"original_sha256":digest(path),"history_sha256":hhash,
                       "context_elo_snapshot":snaps[rid],"forecast":p,"research_only":True,"recommendations_allowed":False})
            status["saved"].append(rid)
        except Exception as e:status["skipped"].append({"race_id":rid,"reason":str(e)})
    dump(DEST/"capture_status.json",status)

def score():
    if not (DEST/"historical_summary.json").exists():return
    paths=sorted((DEST/"prestart").glob("*.json"))
    official=History();cache={};scored=[];pending=[];errors=[]
    for path in paths:
        r=read(path);rid=r["race_id"];day=rid[:10]
        try:
            if r["protocol"]!=json.loads(json.dumps(PROTOCOL)):raise ValueError("Protocol mismatch")
            source=Path(r["original_source"])
            if digest(source)!=r["original_sha256"]:raise ValueError("Original capture changed")
            saved,pred,p4,_=confirm(source);g=stamp(r["generated_at"]);start=stamp(pred["scheduled_start"])
            if day<CUTOFF or not stamp(saved["generated_at"])<=g<start:raise ValueError("Not a timely shadow forecast")
            if day not in cache:cache[day]=official.day(day)
            truth,status=verified_top5(cache[day],pred,r["generated_at"])
            if status!="VERIFIED_OFFICIAL":pending.append({"race_id":rid,"status":status});continue
            p=r["forecast"]
            scored.append({"race_id":rid,"context":p["context"],"support":p["support"],"metrics":metrics(p,truth)})
        except Exception as e:errors.append({"race_id":rid,"error":str(e)})
    scored=scored[:TARGET]
    dump(DEST/"future_rows.json",scored)
    dump(DEST/"future_summary.json",{"protocol":PROTOCOL,"captured":len(paths),"verified":len(scored),"pending":pending,
        "errors":errors,"metrics":summarize_rows(scored),"coverage":coverage(scored),"target_reached":len(scored)>=TARGET,
        "promotion_allowed":False})
    if errors:raise SystemExit(1)

if __name__=="__main__":
    import sys
    mode=sys.argv[1] if len(sys.argv)>1 else "historical"
    {"historical":historical,"capture":capture,"score":score}[mode]()
