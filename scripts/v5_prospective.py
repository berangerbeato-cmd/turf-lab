"""Frozen V5 shadow evaluation: same original V4 captures, no odds or model promotion."""
import gc,gzip,hashlib,json,math,subprocess
from collections import defaultdict,Counter
from datetime import datetime,timezone
from itertools import groupby
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo
import numpy as np
from turf_lab.month_history import identity
from turf_lab.pilot import active
from turf_lab.evidence import dump
from turf_lab.history_sync import History
from turf_lab.v4_multifeature_inference import frozen,enhanced_frame
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import strengths
from scripts.analyze_v4_errors import read,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.score_v4_integrated_prospective import ROOT as SOURCE,confirm
from scripts.score_history_repair_prospective import verified_top5
from scripts.predict_operational import load_history
from scripts.v4_elo_chronology_audit import classified
from scripts.v5_consolidation_research import aligned,compare
from scripts.v5_experimental_validation import load_synergy
from scripts.v5_equipment_neptune_final import load_equipment,equipment_delta
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4
import scripts.v4_hidden_interaction_field as nep
import scripts.v4_interactions_lot1 as l1
import scripts.v4_dynamics_genesis_lot2 as l2
import scripts.v4_equipment_research as eq
import scripts.v4_synergy_superposition_lot3 as l3

CONFIG=Path("config/v5_prospective.json")
ROOT=Path("reports/v5_prospective")
FACTORS=ROOT/"frozen_neptune.json.gz"
LOCK=ROOT/"frozen_neptune_lock.json"
FORECASTS=ROOT/"forecasts"
FILES=("prediction.json","history_repair_shadow_v1_1.json","v4_speed_context.json","v4_aux_context.json","v4_integrated.json")
def now():return datetime.now(timezone.utc)
def stamp(s):
    t=datetime.fromisoformat(s)
    if t.tzinfo is None:raise ValueError("Naive timestamp")
    return t
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def implementation_hashes():
    paths=("scripts/v5_prospective.py","scripts/v4_hidden_interaction_field.py","scripts/v4_interactions_lot1.py","scripts/v4_dynamics_genesis_lot2.py","scripts/v4_equipment_research.py","scripts/v4_synergy_superposition_lot3.py","scripts/v5_equipment_neptune_final.py","scripts/v5_experimental_validation.py","scripts/v4_contextual_elo.py","scripts/v5_consolidation_research.py","scripts/analyze_v4_errors_phase2.py","turf_lab/v4_active_final.py","turf_lab/v4_multifeature_inference.py","turf_lab/stage_ranking.py","turf_lab/pilot.py")
    return {p:sha(p) for p in paths}
def config():
    c=read(CONFIG)
    if c["status"]!="SHADOW_ONLY" or c["recommendations_allowed"] is not False or c["winner"]!=["v4_47","neptune_rank2_converged","genesis_sparse","equipment_all"] or c["rank"]!=["v4_47","neptune_rank2_converged","synergy64_rank"]:
        raise ValueError("Unexpected V5 protocol")
    return c
def graph(records,targets=None,index=None,z=None):
    """Prior-day Elo + observed pair mask. Fit graph when targets is None.
    During capture store counts only for target pairs, not all past edges."""
    ratings=defaultdict(float);edges={};out={};needed=set()
    if targets is not None:
        for r in records:
            if r["race_id"] not in targets:continue
            ids=[identity(p) for p in r["participants"] if p["statut"]=="PARTANT"]
            needed.update(l1.key(a,b) for i,a in enumerate(ids) for b in ids[i+1:])
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        dg=defaultdict(float);ds=defaultdict(float);dn=Counter()
        for race in iterator:
            rid=race["race_id"];ps=[p for p in race["participants"] if p["statut"]=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps];g=np.array([ratings[h] for h in ids])
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate horse")
            if targets is not None and rid in targets:
                n=len(ids);mat=np.zeros((n,n));count=np.zeros((n,n),int)
                for i,a in enumerate(ids):
                    for j in range(i+1,n):
                        b=ids[j];s,num=edges.get(l1.key(a,b),(0.,0))
                        count[i,j]=count[j,i]=num
                        if num==0:mat[i,j]=nep.latent_estimate(index,z,a,b)[0]
                out[rid]={"numbers":nums,"identities":ids,"elo":(ce.center(g)/400.).tolist(),"counts":count.tolist(),"latent":(mat-mat.T).tolist()}
                if any(p.get("ordreArrivee") or p.get("incident") for p in ps):raise ValueError("Target outcomes present")
                continue
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            residual=actual-ce.expected(g[take]);delta=32.*residual.sum(axis=1)/max(1,len(take)-1)
            for i,v in zip(take,delta):dg[ids[i]]+=float(v)
            for i in range(len(take)):
                for j in range(i+1,len(take)):
                    a,b=ids[take[i]],ids[take[j]];k=l1.key(a,b)
                    if targets is not None and k not in needed:continue
                    ds[k]+=float(residual[i,j])*l1.orient(a,b);dn[k]+=1
        for h,v in dg.items():ratings[h]+=v
        for k,v in ds.items():
            s,n=edges.get(k,(0.,0));edges[k]=(s+v,n+dn[k])
    if targets is not None:
        if set(out)!=set(targets):raise ValueError("Missing target graph")
        return out
    adj=defaultdict(dict)
    for (a,b),(s,n) in edges.items():adj[a][b]=(s,n);adj[b][a]=(-s,n)
    return adj
def bootstrap():
    c=config()
    if LOCK.exists() or FACTORS.exists():
        load_factors();return
    if now().astimezone(ZoneInfo("Europe/Paris")).date().isoformat()<c["neptune"]["fit_through"]:raise ValueError("Fit cutoff in future")
    q4.DEST=ROOT/"initial_fit_sources"
    records,_=q4.load()
    if max(r["date"] for r in records)!=c["neptune"]["fit_through"]:raise ValueError("Unexpected graph training cutoff")
    source=digest(records);adj=graph(records);n=len(records);del records;gc.collect()
    ix,z,audit=nep.latent_fit(adj,rank=1,maxiter=1000)
    del adj;gc.collect()
    if audit["status"]!="CONVERGED" or z is None:raise ValueError("NEPTUNE prospective fit did not converge: "+str(audit))
    ROOT.mkdir(parents=True,exist_ok=True)
    data={"index":ix,"factors":z.tolist()}
    FACTORS.write_bytes(gzip.compress(json.dumps(data,sort_keys=True,separators=(",",":")).encode(),mtime=0))
    _,base=frozen();load_synergy(base);load_equipment(base)
    dump(LOCK,{"protocol_sha256":sha(CONFIG),"factor_sha256":sha(FACTORS),"fit_completed_at":now().isoformat(),
       "fit_through":c["neptune"]["fit_through"],"source_sha256":source,"history_races":n,"audit":audit,
       "v4_model_hashes":base["three_new_models_sha256"],"implementation_sha256":implementation_hashes(),"fixed_for_entire_cohort":True})
    print("Frozen prospective NEPTUNE",audit,flush=True)
def load_factors():
    lock=read(LOCK);c=config()
    if lock["protocol_sha256"]!=sha(CONFIG) or lock["factor_sha256"]!=sha(FACTORS) or lock["fit_through"]!=c["neptune"]["fit_through"] or lock["audit"]["status"]!="CONVERGED":raise ValueError("Frozen graph changed")
    if lock["implementation_sha256"]!=implementation_hashes():raise ValueError("Frozen V5 implementation changed")
    raw=json.loads(gzip.decompress(FACTORS.read_bytes()));z=np.asarray(raw["factors"],float);ix=raw["index"]
    if z.shape!=(2,len(ix),1) or set(ix.values())!=set(range(len(ix))) or not np.isfinite(z).all():raise ValueError("Invalid factors")
    return ix,z,lock
def output_path(rid):return FORECASTS/rid[:10]/(rid.split("_")[1]+".json")
def evidence(path):return {f:sha(path.parent/f) for f in FILES}
def archived_at(path):
    # First addition to main, not latest modification. Git commit timestamps
    # are runner-clock evidence, not an external trusted timestamp service.
    t=subprocess.check_output(["git","log","--diff-filter=A","--format=%H %cI","--",str(path)],text=True).splitlines()
    if not t:raise ValueError("Forecast not yet committed")
    commit,ts=t[-1].split(" ",1)
    original=subprocess.check_output(["git","show",commit+":"+str(path)])
    if hashlib.sha256(original).hexdigest()!=sha(path):raise ValueError("First archived evidence changed")
    return stamp(ts)
def compose(r,row,a,b,e,synergy,equipment,bundle,saved):
    ia=aligned(r,row,a);ib=aligned(r,row,b);ie=aligned(r,row,e);n=len(ia)
    mat=np.asarray(a["latent"])[np.ix_(ia,ia)];counts=np.asarray(a["counts"])[np.ix_(ia,ia)]
    if not np.allclose(mat[counts>0],0) or not np.allclose(mat,-mat.T):raise ValueError("Invalid unseen-pair matrix")
    h=mat.sum(axis=1)/max(1,n-1);g=ce.center(np.asarray(b["signals"]["genesis_sparse"])[ib])
    x=l3.normalize(l3.design(r["raw"]),np.asarray(synergy["mean"]),np.asarray(synergy["scale"]))
    stage=l3.adjust(r["stage"],x,synergy["models"]["rank"]["synergy64"])+h
    ex=(np.asarray(e["x"])[ie]-np.asarray(equipment["mean"]))/np.asarray(equipment["scale"])
    dw,_=equipment_delta(r,ex,equipment,"all")
    p=softmax(r["win"]+h+g+dw);nums=r["numbers"]
    best,_=joint_best(strengths(stage,[1]*5),bundle["quinte"]["shortlist_limit"])
    v4best,_=joint_best(strengths(r["stage"],[1]*5),bundle["quinte"]["shortlist_limit"])
    if set(nums[j] for j in v4best)!=set(saved["top5"]["numbers"]):raise ValueError("Archived V4 rank not reproduced")
    if not np.isclose(p.sum(),1.) or not np.isfinite(stage).all():raise ValueError("Invalid V5")
    return {"numbers":nums,"predictions":{"baseline":{"p":r["base"].tolist(),"stage":r["stage"].tolist(),"top5":saved["top5"]["numbers"]},
      "v5":{"p":p.tolist(),"stage":stage.tolist(),"top5":[nums[i] for i in best]}}}
def capture():
    c=config();day=now().astimezone(ZoneInfo("Europe/Paris")).date().isoformat()
    if not c["first_eligible_date"]<=day<=c["last_eligible_date"]:return
    ix,z,lock=load_factors()
    if (ROOT/"summary.json").exists() and read(ROOT/"summary.json").get("validation_ready"):return
    locked_at=archived_at(LOCK)
    if locked_at>now() or locked_at<stamp(lock["fit_completed_at"]):raise ValueError("Graph archive timestamp invalid")
    paths=[];skips=[]
    for p in sorted((SOURCE/day).glob("*/v4_integrated.json")):
        try:
            saved,original,p4,_=confirm(p);rid=saved["race_id"]
            if output_path(rid).exists():continue
            start=stamp(original["scheduled_start"])
            if not locked_at<=stamp(saved["generated_at"])<now()<start:raise ValueError("Not a new prestart capture after frozen graph")
            # Must be original V4 already archived by its own collector.
            if not stamp(saved["generated_at"])<=archived_at(p)<start:raise ValueError("V4 archive too late")
            paths.append((p,saved,original,p4))
        except (ValueError,OSError,KeyError,TypeError) as err:skips.append({"source":str(p),"reason":str(err)})
    if not paths:
        dump(ROOT/"capture_status.json",{"date":day,"checked_at":now().isoformat(),"new":0,"skipped":skips});return
    today=now().astimezone(ZoneInfo("Europe/Paris")).date()
    history,_=load_history(today,day);policy=read("config/full_history_protocol.json")
    history=[r for r in history if r["date"]<day and r["date"][:7] not in policy["excluded_months"] and r["race_id"] not in policy["excluded_races"]]
    history_sha=digest(history);eligible=[]
    for p,saved,original,p4 in paths:
        if original["history_sha256"]!=history_sha:skips.append({"source":str(p),"reason":"Prior history differs from original V4"})
        else:eligible.append((p,saved,original,p4))
    if not eligible:
        dump(ROOT/"capture_status.json",{"date":day,"checked_at":now().isoformat(),"new":0,"skipped":skips});return
    targets={original["race_id"]:None for _,_,original,_ in eligible}
    records=history+[original["target_snapshot"] for _,_,original,_ in eligible]
    a=graph(records,targets,ix,z);b,_=l2.snapshots(records,targets);e,_=eq.snapshots(records,targets)
    del records,history;gc.collect()
    objects,base=frozen();activation,bundle,_=activated()
    if base["three_new_models_sha256"]!=lock["v4_model_hashes"]:raise ValueError("V4 base changed")
    _,synergy=load_synergy(base);equipment=load_equipment(base);created=[]
    for p,saved,original,p4 in eligible:
        rid=saved["race_id"]
        try:
            if now()>=stamp(original["scheduled_start"]):raise ValueError("Late completion")
            runners,_,_,_,_=enhanced_frame(original,read(p.parent/FILES[1]),read(p.parent/FILES[2]),read(p.parent/FILES[3]),p.parent/FILES[0],stamp(saved["generated_at"]))
            target=original["target_snapshot"];row={**target,"runners":runners}
            r=l3.pack(row,[],objects,activation,bundle)
            if not np.allclose(r["base"],[p4[n] for n in r["numbers"]],atol=1e-12,rtol=0):raise ValueError("V4 probability parity failure")
            pred=compose(r,row,a[rid],b[rid],e[rid],synergy,equipment,bundle,saved)
            finished=now()
            if finished>=stamp(original["scheduled_start"]):raise ValueError("Late V5 forecast")
            dest=output_path(rid)
            if dest.exists():raise ValueError("Immutable forecast exists")
            dump(dest,{"version":c["version"],"race_id":rid,"status":"PRESTART_SHADOW","generated_at":finished.isoformat(),
                "scheduled_start":original["scheduled_start"],"source":str(p),"source_sha256":evidence(p),
                "history_sha256":history_sha,"protocol_sha256":sha(CONFIG),"factor_sha256":lock["factor_sha256"],
                "graph_lock_sha256":sha(LOCK),"research_only":True,"recommendations_allowed":False,**pred})
            created.append(rid)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as err:skips.append({"source":str(p),"reason":str(err)})
    dump(ROOT/"capture_status.json",{"date":day,"checked_at":now().isoformat(),"new":len(created),"created":created,"skipped":skips})
    print("V5 new",created,"skips",skips,flush=True)
def score():
    c=config();_,_,lock=load_factors();history=History();cache={};scored=[];pending=[];invalid=[];unarchived=[]
    for path in sorted(FORECASTS.glob("*/*.json")):
        try:
            f=read(path);rid=f["race_id"];day=rid[:10];src=Path(f["source"])
            if output_path(rid)!=path or not c["first_eligible_date"]<=day<=c["last_eligible_date"]:raise ValueError("Invalid cohort identity")
            if f["status"]!="PRESTART_SHADOW" or f["recommendations_allowed"] is not False or f["protocol_sha256"]!=sha(CONFIG) or f["factor_sha256"]!=lock["factor_sha256"] or f["graph_lock_sha256"]!=sha(LOCK) or f["source_sha256"]!=evidence(src):raise ValueError("Frozen evidence changed")
            saved,original,p4,_=confirm(src);generated=stamp(f["generated_at"]);start=stamp(original["scheduled_start"])
            try:committed=archived_at(path)
            except ValueError:unarchived.append(rid);continue
            if not archived_at(LOCK)<=stamp(saved["generated_at"])<=generated<=committed<start or f["scheduled_start"]!=original["scheduled_start"] or rid!=original["race_id"] or f["history_sha256"]!=original["history_sha256"]:raise ValueError("Forecast or archive not prestart")
            nums=f["numbers"]
            if set(nums)!={n for n,p in p4.items() if p>0} or not np.allclose(f["predictions"]["baseline"]["p"],[p4[n] for n in nums],atol=1e-12,rtol=0) or f["predictions"]["baseline"]["top5"]!=saved["top5"]["numbers"]:raise ValueError("V4 field changed")
            for m in f["predictions"].values():
                p=np.asarray(m["p"]);s=np.asarray(m["stage"])
                if p.shape!=(len(nums),) or s.shape!=(5,len(nums)) or not np.isfinite(s).all() or not np.isfinite(p).all() or np.any(p<=0) or not np.isclose(p.sum(),1.) or len(set(m["top5"]))!=5 or not set(m["top5"])<=set(nums):raise ValueError("Invalid prediction")
            if day not in cache:cache[day]=history.day(day)
            timing={};order,status=verified_top5(cache[day],original,committed.isoformat(),timing)
            item={"race_id":rid,"source":str(path),"official_status":status,"archive_time":committed.isoformat(),"start_reconciliation":timing}
            if order is None:pending.append(item);continue
            scored.append({**item,"metrics":ce.metrics(f,order)})
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as err:invalid.append({"source":str(path),"error":str(err)})
    # Deterministic chronological first 200, no selection by metric.
    scored.sort(key=lambda r:r["race_id"]);primary=scored[:c["target_verified_pairs"]]
    # Checkpoint reports are descriptive interim analyses, not stopping rules.
    checkpoints={}
    for n in c["checkpoints"]:
        if len(primary)>=n:checkpoints[str(n)]={m:compare(primary[:n],m,"baseline") for m in ("baseline","v5")}
    all_v4=[p for p in SOURCE.glob("*/*/v4_integrated.json") if c["first_eligible_date"]<=p.parent.parent.name<=c["last_eligible_date"]]
    missing=[str(p) for p in all_v4 if not output_path(read(p)["race_id"]).exists()]
    dump(ROOT/"summary.json",{"version":c["version"],"checked_at":now().isoformat(),"target":c["target_verified_pairs"],
       "v4_captures_since_start":len(all_v4),"paired_captures":len(list(FORECASTS.glob("*/*.json"))),"verified_pairs":len(primary),
       "verified_total":len(scored),"pending":pending,"invalid":invalid,"unarchived":unarchived,"missing_v5":missing,
       "scored":primary,"checkpoints":checkpoints,"current_metrics":{m:compare(primary,m,"baseline") for m in ("baseline","v5")} if primary else {},
       "validation_ready":len(primary)>=c["target_verified_pairs"],"research_only":True,"recommendations_allowed":False,
       "limitations":["Git first-add commit timestamps and immutable source hashes provide runner-clock archive evidence, not independent trusted timestamping.","No betting or profitability inference.","Potential missing pairs from delayed runner scheduling are reported."]})
    print("V5 paired verification",len(primary),"of",c["target_verified_pairs"],flush=True)
if __name__=="__main__":
    import sys
    {"bootstrap":bootstrap,"capture":capture,"score":score}[sys.argv[1]]()
