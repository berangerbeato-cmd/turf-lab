"""Paired prospective sporting audit only. V3, V4, fixed 50-input candidate.
No model promotion, no odds, no market inference. Never recreate past observations.
"""
import argparse,hashlib,json,math,subprocess
from collections import defaultdict,Counter
from datetime import datetime,timezone,timedelta
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo
import numpy as np
from scipy.special import expit
from turf_lab.history_sync import History,audit
from turf_lab.evidence import dump
from turf_lab.month_history import identity
from turf_lab.connections import entity
from turf_lab.pilot import active,probabilities,vector
from turf_lab.v4_multifeature_inference import frozen,enhanced_frame
from turf_lab.v4_next_research import apply_context
from turf_lab.v4_active_final import residual_dq
from scripts.train_v4_full import rank_top5
from scripts.score_v4_integrated_prospective import ROOT as SOURCE,confirm
from scripts.score_history_repair_prospective import verified_top5
import re,unicodedata

ROOT=Path("reports/full50_prospective")
MODELS=Path("models/v4_full50_research")
FILES=("prediction.json","history_repair_shadow_v1_1.json","v4_speed_context.json","v4_aux_context.json","v4_integrated.json")
START="2026-12-15"
END="2027-03-22"
TARGET=200
LABELS=("V3","V4","FULL50")
POLICY={"start":START,"end":END,"target":TARGET,"models":list(LABELS),"daily_plan":"existing fixed first ten selected French harness races","outcome":"first 200 common verified unique Top5; ordered chronologically; no late capture or field changes","rank_comparison":"V3 win score order; V4 and FULL50 same conditional greedy stage rule (not V4 joint selection)","research_only":True,"recommendations_allowed":False,"no_market":True}
def now():return datetime.now(timezone.utc)
def stamp(s):
    t=datetime.fromisoformat(s)
    if t.tzinfo is None:raise ValueError("naive timestamp")
    return t
def read(p):return json.loads(Path(p).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def digest(obj):return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def archived_at(path):
    path=Path(path)
    lines=subprocess.check_output(["git","log","--diff-filter=A","--format=%H %cI","--",str(path)],text=True).splitlines()
    if not lines:raise ValueError("not yet archived")
    commit,ts=lines[-1].split(" ",1)
    original=subprocess.check_output(["git","show",commit+":"+str(path)])
    if hashlib.sha256(original).hexdigest()!=sha(path):raise ValueError("immutable archive changed")
    return stamp(ts)
def load_models():
    lock=read(MODELS/"frozen.json")
    if lock["version"]!="V4_50_FULL_SPORT_RESEARCH" or lock["features"]!=50 or lock["recommendations_allowed"] is not False:raise ValueError("candidate lock")
    out={}
    for file,h in lock["model_hashes"].items():
        if sha(MODELS/file)!=h:raise ValueError("candidate digest "+file)
        out[file.split(".")[0]]=read(MODELS/file)
    assert len(out["winner"]["model"]["transform"]["mean"])==50
    assert len(out["ranking"]["mean"])==50
    return lock,out
def norm(x):return ''.join(c for c in unicodedata.normalize("NFKD",str(x or "").upper()) if not unicodedata.combining(c))
def desc(r):
    c=r.get("course",{});txt=norm(c.get("conditions"));p=c.get("montantPrix")
    lp=math.log(p) if isinstance(p,(int,float)) and not isinstance(p,bool) and math.isfinite(p) and p>0 else None
    m=re.search(r'\bCOURSE\s+([A-G])\b',txt)
    return lp,ord(m[1])-ord("D") if m else None
def history_stats(records):
    owner=defaultdict(lambda:[0.,0]);prize=defaultdict(lambda:[0.,0]);cat=defaultdict(lambda:[0.,0])
    for r in records:
        lp,cl=desc(r);ps=[p for p in r["participants"] if p["statut"]!="NON_PARTANT"];n=len(ps)
        if n<2:continue
        for p in ps:
            h=identity(p);k=p.get("ordreArrivee");inc=norm(p.get("incident"));fault=inc.startswith("DISQUALIFIE") or inc=="DISTANCE"
            if lp is not None:prize[h][0]+=lp;prize[h][1]+=1
            if cl is not None:cat[h][0]+=cl;cat[h][1]+=1
            name=entity(p.get("proprietaire"))
            if name and (fault or type(k)==int and 1<=k<=n):
                owner[name][0]+=-.5 if fault else (n-k)/(n-1)-.5
                owner[name][1]+=1
    return owner,prize,cat
def scalar(p,target,stats):
    owner,prize,cat=stats;h=identity(p);lp,cl=desc(target)
    op={"POSITIF":1.,"NEUTRE":0.,"NEGATIF":-1.}.get(norm(p.get("avisEntraineur")))
    name=entity(p.get("proprietaire"));trainer=entity(p.get("entraineur"))
    a=owner.get(name,(0,0));own=a[0]/(a[1]+20) if name and name!=trainer and a[1] else None
    pp=prize.get(h,(0,0));cc=cat.get(h,(0,0));vals=[]
    if lp is not None and pp[1]:vals.append((lp-pp[0]/pp[1])/math.log(2))
    if cl is not None and cc[1]:vals.append(cc[0]/cc[1]-cl)
    return [op,own,sum(vals)/len(vals) if vals else None]
def history_for(today):
    # Reproduce the frozen capture history's compact representation exactly.
    policy=read("config/full_history_protocol.json")
    states=audit(today);yesterday=(today-timedelta(days=1)).isoformat()
    recent=next(s for s in states if s["date"]==yesterday)
    if recent["programme"] is None or (recent["expected"] and not recent["records"]):raise ValueError("prior day absent")
    keys=('numPmu','nom','nomMere','nomPere','idCheval','statut','ordreArrivee','incident','driver','entraineur','deferre','age','sexe','reductionKilometrique','tempsObtenu','handicapDistance')
    day=today.isoformat()
    raw=[r for s in states for r in s["records"] if r["date"]<day and r["race_id"] not in policy["excluded_races"] and sum(p.get("ordreArrivee")==1 for p in r["participants"])==1]
    if len({r["race_id"] for r in raw})!=len(raw):raise ValueError("duplicate history")
    def compact(r):
        return {**{k:r[k] for k in ('date','race_id','venue','country','start_type','distance_m','scheduled_start_ms')},'course':{'conditions':r.get('course',{}).get('conditions')},'participants':[{k:p[k] for k in keys if k in p} for p in r['participants']]}
    filtered=[r for r in raw if r["date"][:7] not in policy["excluded_months"]]
    return {digest([compact(r) for r in raw]),digest([compact(r) for r in filtered])},history_stats(filtered)
def full_prob(row,m):
    raw=probabilities(row,m["winner"]["model"]);t=m["winner"]["temperature"]
    p={h["number"]:raw[h["number"]]**(1/t) for h in active(row)}
    s=sum(p.values());p={n:v/s for n,v in p.items()}
    p,_=apply_context(p,row["venue"],row["start_type"],row["distance_m"],m["context"]["context"])
    dq=m["dq"];w=np.asarray(dq["weights"]);x=np.asarray([vector(h["features"],dq["transform"]) for h in active(row)])
    q=expit(w[0]+x@w[1:]);d={h["number"]:float(np.clip(v,1e-8,1-1e-8)) for h,v in zip(active(row),q)}
    p=residual_dq(p,d,m["context"]["dq_tilt"]);p.update({h["number"]:0. for h in row["runners"] if h["non_runner"]})
    return p
def path_for(rid):return ROOT/"forecasts"/rid[:10]/(rid.split("_")[1]+".json")
def capture():
    lock,m=load_models()
    day=now().astimezone(ZoneInfo("Europe/Paris")).date();date=day.isoformat()
    if not START<=date<=END:return
    plan=SOURCE/date/"selection_plan.json"
    if not plan.exists():return
    planobj=read(plan)
    if planobj["selection_rule"]!="SCHEDULED_FIRST_TEN_FRENCH_HARNESS_WITH_40MIN_LEAD_V2" or len(planobj["selected"])>10:raise ValueError("unexpected daily plan")
    approved={a["race_id"] for a in planobj["selected"]}
    paths=[];skips=[];created=[]
    for src in sorted((SOURCE/date).glob("*/v4_integrated.json")):
        try:
            v=read(src);rid=v["race_id"]
            if rid not in approved or path_for(rid).exists():continue
            end=stamp(read(src.parent/"prediction.json")["scheduled_start"])
            if now()+timedelta(minutes=5)>=end:raise ValueError("insufficient prestart margin")
            if max(archived_at(src.parent/f) for f in FILES)>=end:raise ValueError("late baseline archive")
            paths.append(src)
        except (ValueError,OSError,KeyError,TypeError) as e:skips.append({"source":str(src),"reason":str(e)})
    if paths:
        hashes,stats=history_for(day)
        base,_=frozen()
        for src in paths:
            try:
                saved,pred,p4,p3=confirm(src);rid=pred["race_id"];end=stamp(pred["scheduled_start"])
                if pred["history_sha256"] not in hashes:raise ValueError("history has changed; no retrospective substitution")
                if not stamp(saved["generated_at"])<=archived_at(src)<now()<end:raise ValueError("late capture")
                t=pred["target_snapshot"];by={p["numPmu"]:p for p in t["participants"]}
                rr,_,_,_,_=enhanced_frame(pred,read(src.parent/FILES[1]),read(src.parent/FILES[2]),read(src.parent/FILES[3]),src.parent/FILES[0],stamp(saved["generated_at"]))
                old={**t,"runners":rr};new=dict(old,runners=[])
                cv=Counter()
                for h in rr:
                    p=by[h["number"]]
                    if identity(p)!=h["horse_id"] or len(h["features"])!=47:raise ValueError("runner mismatch")
                    vals=scalar(p,t,stats)
                    if not h["non_runner"]:
                        cv["active"]+=1
                        for i,v in enumerate(vals):cv[str(i)]+=v is not None
                    new["runners"].append(dict(h,features=list(h["features"])+vals))
                p50=full_prob(new,m)
                modelpred={"V3":{"p":p3,"rank":sorted((n for n,p in p3.items() if p>0),key=lambda n:(-p3[n],n))[:5]},
                    "V4":{"p":p4,"rank":rank_top5(old,base["ranking"])},
                    "FULL50":{"p":p50,"rank":rank_top5(new,m["ranking"])}}
                active_nums={h["number"] for h in active(new)}
                for v in modelpred.values():
                    if set(v["p"])!=set(by) or abs(sum(v["p"].values())-1)>1e-9 or len(set(v["rank"]))!=5 or not set(v["rank"])<=active_nums:raise ValueError("invalid common field")
                finished=now()
                if finished>=end:raise ValueError("late completion")
                dest=path_for(rid)
                if dest.exists():raise ValueError("immutable capture")
                dump(dest,{"race_id":rid,"status":"PRESTART_SHADOW","generated_at":finished.isoformat(),"scheduled_start":pred["scheduled_start"],"source":str(src),"source_hashes":{f:sha(src.parent/f) for f in FILES},"model_hashes":lock["model_hashes"],"history_sha256":pred["history_sha256"],"coverage":dict(cv),"models":modelpred,"recommendations_allowed":False})
                created.append(rid)
            except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:skips.append({"source":str(src),"reason":str(e)})
    dump(ROOT/"capture_status"/(date+".json"),{"date":date,"checked_at":now().isoformat(),"new":len(created),"created":created,"skips":skips})
def metrics(entry,truth):
    p={int(n):v for n,v in entry["p"].items()};r=entry["rank"]
    out={"log_loss":-math.log(max(1e-15,p[truth[0]])),"brier":sum((v-int(n==truth[0]))**2 for n,v in p.items()),"top1":int(max(p,key=lambda n:(p[n],-n))==truth[0])}
    for k in (3,4,5):out["top"+str(k)+"_exact"]=int(set(r[:k])==set(truth[:k]));out["top"+str(k)+"_overlap"]=len(set(r[:k])&set(truth[:k]))
    return out
def calibration(entry,truth):
    bins=[[0,0.,0] for _ in range(10)]
    for n,p in entry["p"].items():
        if p<=0:continue
        b=bins[min(9,int(10*p))]
        b[0]+=1;b[1]+=p;b[2]+=int(int(n)==truth[0])
    return bins
def aggregate(rows):
    if not rows:return {}
    out={m:{k:mean(r["metrics"][m][k] for r in rows) for k in rows[0]["metrics"][m]} for m in LABELS}
    for m in LABELS:
        bins=[[sum(r["calibration"][m][i][j] for r in rows) for j in range(3)] for i in range(10)]
        out[m]["runner_ece"]=sum(abs(b[1]-b[2]) for b in bins)/sum(b[0] for b in bins)
        out[m]["calibration_bins"]=bins
    return out
def score():
    lock,_=load_models();hist=History();cache={};scored=[];pending=[];invalid=[]
    paths=sorted(ROOT.glob("forecasts/*/*.json"))
    for dest in paths:
        try:
            f=read(dest);rid=f["race_id"];src=Path(f["source"]);pred=read(src.parent/"prediction.json")
            if f["status"]!="PRESTART_SHADOW" or f["recommendations_allowed"] is not False or f["model_hashes"]!=lock["model_hashes"] or f["source_hashes"]!={x:sha(src.parent/x) for x in FILES} or f["history_sha256"]!=pred["history_sha256"]:raise ValueError("evidence changed")
            if path_for(rid)!=dest or not START<=rid[:10]<=END or set(f["models"])!=set(LABELS):raise ValueError("invalid scope")
            try:committed=archived_at(dest)
            except ValueError as e:
                if str(e)=="not yet archived":pending.append({"race_id":rid,"reason":"awaiting archive"});continue
                raise
            if not stamp(f["generated_at"])<=committed<stamp(f["scheduled_start"]):raise ValueError("late archive")
            day=rid[:10]
            if day not in cache:cache[day]=hist.day(day)
            truth,status=verified_top5(cache[day],pred,committed.isoformat())
            if truth is None:
                pending.append({"race_id":rid,"reason":status});continue
            scored.append({"race_id":rid,"start":f["scheduled_start"],"metrics":{m:metrics(f["models"][m],truth) for m in LABELS},"calibration":{m:calibration(f["models"][m],truth) for m in LABELS}})
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:invalid.append({"source":str(dest),"reason":str(e)})
    scored.sort(key=lambda x:(x["start"],x["race_id"]))
    primary=scored[:TARGET]
    # Calibration: pooled fixed probability bins on precisely the same 200 races.
    plans=[read(p) for p in sorted(SOURCE.glob("*/selection_plan.json")) if START<=p.parent.name<=END]
    summary={"planned":sum(len(p["selected"]) for p in plans),"policy":POLICY,"checked_at":now().isoformat(),"captured":len(paths),"verified":len(primary),"target":TARGET,"pending":pending,"invalid":invalid,"metrics":aggregate(primary),"checkpoints":{str(k):aggregate(primary[:k]) for k in (50,100,200) if len(primary)>=k},"scored":primary,"validation_ready":len(primary)>=TARGET,"promotion":False}
    dump(ROOT/"summary.json",summary);print("FULL50 common verified",len(primary),"of",TARGET,flush=True)
def selftest():
    p={"numPmu":1,"nom":"AAA","nomMere":"BBB","nomPere":"CCC","avisEntraineur":"POSITIF","proprietaire":"X","entraineur":"Y"}
    t={"course":{"montantPrix":200,"conditions":"Course C"}}
    h=identity(p)
    assert np.allclose(scalar(p,t,({"X":[2,20]},{h:[math.log(100),1]},{h:[0,1]})),[1,.05,1])
    assert scalar(dict(p,avisEntraineur=None,proprietaire="Y"),t,({},{},{}))==[None,None,None]
    assert calibration({"p":{"1":.6,"2":.4}},[1,2])[6]==[1,.6,1]
    assert metrics({"p":{"1":.6,"2":.4},"rank":[1,2,3,4,5]},[1,2,3,4,5])["top5_exact"]==1
    print("FULL50 prospective selftest OK")
def main():
    a=argparse.ArgumentParser();a.add_argument("--self-test",action="store_true");args=a.parse_args()
    if args.self_test: selftest();load_models();return
    summary=ROOT/"summary.json"
    if summary.exists() and read(summary).get("validation_ready"):print("200 common verified; stopped");return
    try:
        capture()
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:
        print("Capture blocked:",e,flush=True)
        score()
        raise
    score()
if __name__=="__main__":main()
