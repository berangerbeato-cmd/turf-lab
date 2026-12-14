"""JANUS phase 3: offline historical evaluation; no real-world predictions or promotions.
Rebuild V4's frozen historical input path, compare adverse-outcome models, then
assess whether adversity scores add conditional information in historical evaluation.
"""
import gzip,hashlib,json,math,gc
from pathlib import Path
from collections import defaultdict
import numpy as np
from scipy.special import expit,logit,logsumexp
from scipy.optimize import minimize
from scripts.train_available_history_v3 import sources
from turf_lab.available_history_research import available_features
from turf_lab.v4_retrain_data import reconcile,v4_rows,load_paired_cohort
from turf_lab.v4_speed_data import raw_pace_records,dated_speed_features,append_speed
from turf_lab.v4_multi_features import bring_historical_money,derive,attach
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import apply_context,predict_dq,dq_label
from turf_lab.pilot import probabilities
from turf_lab.month_history import identity

def read(p):return json.loads(Path(p).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,obj):Path(p).write_text(json.dumps(obj,indent=2))
def stage(s,**kw):print(s,json.dumps(kw),flush=True)

def rebuild():
    m=read("reports/full_history/datasets/manifest.json");frames={}
    for split,meta in m["splits"].items():
        if sha(meta["file"])!=meta["sha256"]:raise ValueError("Frozen cohort digest changed")
        with gzip.open(meta["file"],"rt") as f:frames[split]=[json.loads(l) for l in f]
        if len(frames[split])!=meta["races"]:raise ValueError("Cohort count mismatch")
    records,raw_manifests=sources()
    historic,audit=available_features(records,sum(frames.values(),[]),read("config/v4_full_training.json")["dq_prior_strength"])
    cohorts,eligible,lock=load_paired_cohort()
    reconciled,repair,changes=reconcile(historic,cohorts,eligible)
    expected=read("reports/v4_speed/evaluation.json")["history_repaired_runners"]
    if repair["runners_repaired"]!=expected:raise ValueError("Repaired cohort mismatch")
    origins=v4_rows(reconciled);del historic,reconciled,cohorts,eligible;gc.collect()
    timing=raw_pace_records(records)
    speeds,sa=dated_speed_features(timing,read("config/speed_v7_protocol.json"))
    base43,_=append_speed(origins,speeds);del origins,timing,speeds;gc.collect()
    money=bring_historical_money(records)
    aux,aa=derive(base43,money)
    combined,_=attach(base43,aux);del base43,aux,money;gc.collect()
    lookup={r["race_id"]:r for r in combined}
    order={s:[lookup[x["race_id"]] for x in rows] for s,rows in frames.items()}
    stage("V4_47_REBUILT",races={k:len(v) for k,v in order.items()},repaired=repair["runners_repaired"])
    return order,records,m

def opinions(ids):
    out={}
    for mf in sorted(Path("data").glob("month_*/manifest.json")):
        for f in read(mf)["partitions"]:
            rid=f["race_id"]
            if rid not in ids:continue
            raw=gzip.decompress(Path(f["file"]).read_bytes())
            if hashlib.sha256(raw).hexdigest()!=f["sha256"]:raise ValueError("Opinion evidence digest")
            r=json.loads(raw)
            out[rid]={p["numPmu"]:(identity(p),str(p.get("avisEntraineur") or "").upper()) for p in r["participants"]}
    if set(out)!=ids:raise ValueError("Opinion cohort missing")
    return out

def matrices(order,records):
    model,lock=frozen();activation,bundle,_=activated()
    win=model["winner"]; by={r["race_id"]:r for r in records}
    op=opinions({r["race_id"] for rows in order.values() for r in rows})
    groups={};out={}
    for split,rows in order.items():
        dq=predict_dq(rows,bundle["disqualification"])
        xx=[];oo=[];vv=[];yy=[];ww=[];dd=[];sizes=[]
        for r in rows:
            rid=r["race_id"];ps={p["numPmu"]:p for p in by[rid]["participants"]}
            hs=[h for h in r["runners"] if not h["non_runner"]]
            if len(hs)<2 or any(len(h["features"])!=47 for h in hs):raise ValueError("Feature mismatch")
            raw=probabilities(r,win["model"])
            z={h["number"]:max(1e-15,raw[h["number"]])**(1/win["temperature"]) for h in hs}
            norm=sum(z.values());z={n:v/norm for n,v in z.items()}
            z,_=apply_context(z,r["venue"],r["start_type"],r["distance_m"],bundle["race_context"])
            z=residual_dq(z,dq[rid],activation["coefficient"])
            classified=sorted(ps[h["number"]]["ordreArrivee"] for h in hs if dq_label(ps[h["number"]])==0)
            rear=classified[int(.75*len(classified))] if len(classified)>=4 else None
            last=classified[-2] if len(classified)>=4 else None
            sizes.append(len(hs))
            for h in hs:
                n=h["number"];p=ps[n];status=dq_label(p);rank=p["ordreArrivee"]
                if identity(p)!=h["horse_id"] or op[rid][n][0]!=h["horse_id"]:raise ValueError("Identity mismatch")
                o=op[rid][n][1]
                xx.append([np.nan if v is None else float(v) for v in h["features"]])
                oo.append([int(o=="NEGATIF"),int(o=="POSITIF"),int(o not in ("NEGATIF","POSITIF","NEUTRE"))])
                vv.append([math.log(max(1e-15,z[n])*len(hs)),float(logit(np.clip(dq[rid][n],1e-6,1-1e-6))),math.log(len(hs))])
                yy.append([np.nan if status is None else status,
                    np.nan if status!=0 or rear is None else int(rank>=rear),
                    np.nan if status!=0 or last is None else int(rank>=last)])
                ww.append(int(h["won"]));dd.append(r["date"])
        out[split]=dict(X=np.array(xx),O=np.array(oo),V=np.array(vv),Y=np.array(yy),W=np.array(ww),D=np.array(dd),sizes=np.array(sizes))
        stage("MATRIX",split=split,races=len(sizes),runners=len(ww))
    return out

def logistic_fit(x,y,ridge=.003):
    if len(y)<1000 or len(set(y))!=2:raise ValueError("Insufficient binary observations")
    def fun(w):
        z=x@w[1:]+w[0];err=expit(z)-y
        loss=np.mean(np.logaddexp(0,z)-y*z)+.5*ridge*np.dot(w[1:],w[1:])
        return loss,np.r_[np.mean(err),x.T@err/len(y)+ridge*w[1:]]
    init=np.zeros(x.shape[1]+1);init[0]=logit(y.mean())
    opt=minimize(fun,init,jac=True,method="L-BFGS-B",options={"maxiter":200,"ftol":1e-9})
    if not opt.success or not np.isfinite(opt.x).all():raise ValueError("Binary fit failed "+str(opt.message))
    return opt.x
def score(x,w):return x@w[1:]+w[0]
def transform(x,mean,sd):
    missing=~np.isfinite(x);return np.c_[np.where(missing,0,(x-mean)/sd),missing.astype(float)]
def metrics(y,p,dates,ref=None):
    p=np.clip(p,1e-8,1-1e-8);loss=-y*np.log(p)-(1-y)*np.log1p(-p)
    r=dict(n=len(y),event_rate=float(y.mean()),predicted_rate=float(p.mean()),log_loss=float(loss.mean()),brier=float(np.mean((y-p)**2)))
    if ref is not None:
        q=np.clip(ref,1e-8,1-1e-8);d=loss+y*np.log(q)+(1-y)*np.log1p(-q)
        daily=defaultdict(list)
        for day,v in zip(dates,d):daily[day].append(v)
        centered=np.array([sum(v)-len(v)*d.mean() for v in daily.values()])
        se=np.sqrt(len(centered)/(len(centered)-1)*np.sum(centered**2))/len(d)
        r.update(delta_log_loss=float(d.mean()),approx_day_ci=[float(d.mean()-1.96*se),float(d.mean()+1.96*se)])
    return r
def prepare(m):
    mu=np.nanmean(m["train"]["X"],axis=0);sd=np.maximum(.01,np.nanstd(m["train"]["X"],axis=0))
    if not np.isfinite(mu).all() or not np.isfinite(sd).all():raise ValueError("Unusable feature dimension")
    for d in m.values():
        d["J"]=transform(d.pop("X"),mu,sd);d["JO"]=np.c_[d["J"],d["O"]]
    return mu,sd

def winner_fit(arr,y,sizes,ridge=.001):
    starts=np.r_[0,np.cumsum(sizes)[:-1]]
    if np.any(np.add.reduceat(y,starts)!=1):raise ValueError("Unique winner required")
    g=np.repeat(np.arange(len(sizes)),sizes)
    def fun(w):
        z=arr@w;mx=np.maximum.reduceat(z,starts);e=np.exp(z-mx[g]);s=np.add.reduceat(e,starts);p=e/s[g]
        loss=np.mean(np.log(s)+mx-np.add.reduceat(z*y,starts))+.5*ridge*np.dot(w,w)
        return loss,arr.T@(p-y)/len(sizes)+ridge*w
    opt=minimize(fun,np.r_[1.,np.zeros(arr.shape[1]-1)],jac=True,method='L-BFGS-B',options={'maxiter':100})
    if not opt.success:raise ValueError("Conditional validation fit failed")
    return opt.x
def win_losses(arr,w,y,sizes):
    starts=np.r_[0,np.cumsum(sizes)[:-1]];g=np.repeat(np.arange(len(sizes)),sizes)
    z=arr@w;mx=np.maximum.reduceat(z,starts);sumex=np.add.reduceat(np.exp(z-mx[g]),starts)
    losses=np.log(sumex)+mx-np.add.reduceat(z*y,starts)
    return losses

def main():
    order,records,manifest=rebuild()
    m=matrices(order,records);del order,records;gc.collect()
    mu,sd=prepare(m);tr=m['train'];va=m['validation'];te=m['test']
    early=va["D"]<"2025-07-01";late=~early
    results={};fitparams={};preds={s:{} for s in ("validation","test")}
    for j,end in enumerate(("DQ_known","rear_classified","last2_classified")):
        output={};fitparams[end]={}
        train=np.isfinite(tr["Y"][:,j]);cal=early&np.isfinite(va["Y"][:,j]);test=np.isfinite(te["Y"][:,j])
        for name,col in [('V4_reference','V'),('JANUS47','J'),('JANUS47_opinion','JO')]:
            w=logistic_fit(tr[col][train],tr["Y"][train,j])
            c=logistic_fit(score(va[col][cal],w)[:,None],va["Y"][cal,j],ridge=.00001)
            fitparams[end][name]={"weights":w.tolist(),"calibration":c.tolist()}
            for s in ("validation","test"):
                z=score(m[s][col],w);p=expit(c[0]+c[1]*z);preds[s][(end,name)]=p
            pp=preds["test"][(end,name)][test]
            ref=None if name=='V4_reference' else preds["test"][(end,'V4_reference')][test]
            output[name]=metrics(te["Y"][test,j],pp,te["D"][test],ref)
        results[end]=output;stage("ADVERSE_METRICS",endpoint=end,metrics=output)
    # Independent research comparison: both reference and combined fit on 2025 H2,
    # after fitting adverse heads on 2022-24 and calibration on 2025 H1.
    def design(s,kind):
        d=m[s];v=d["V"][:,0]
        if kind=="V4_recalibrated":return v[:,None]
        name='JANUS47' if kind=='V4_plus_JANUS47' else 'JANUS47_opinion'
        # Explicitly separate DQ from conditional rear; no ad hoc inversion or product.
        return np.c_[v,*[logit(np.clip(preds[s][(end,name)],1e-6,1-1e-6)) for end in ("DQ_known","rear_classified","last2_classified")]]
    # Every course belongs wholly to one date split.
    offsets=np.r_[0,np.cumsum(va["sizes"])[:-1]];latesizes=va["sizes"][late[offsets]]
    testoffsets=np.r_[0,np.cumsum(te["sizes"])[:-1]];testdays=te["D"][testoffsets]
    winner={};lossref=None
    for kind in ("V4_recalibrated","V4_plus_JANUS47","V4_plus_JANUS47_opinion"):
        w=winner_fit(design("validation",kind)[late],va["W"][late],latesizes)
        loss=win_losses(design("test",kind),w,te["W"],te["sizes"])
        rr=dict(log_loss=float(loss.mean()),weights=w.tolist(),races=len(loss))
        if lossref is None:lossref=loss
        else:
            d=loss-lossref;daily=defaultdict(list)
            for day,v in zip(testdays,d):daily[day].append(v)
            u=np.array([sum(v)-len(v)*d.mean() for v in daily.values()])
            se=np.sqrt(len(u)/(len(u)-1)*np.sum(u**2))/len(d)
            rr.update(delta_log_loss=float(d.mean()),approx_day_ci=[float(d.mean()-1.96*se),float(d.mean()+1.96*se)])
        winner[kind]=rr
    out=dict(status="EXPLORATORY_REUSED_2026",adverse_results=results,winner_research_comparison=winner,feature_count=47,
             dates={"train":"2022-2024","adverse_calibration":"2025 H1","conditional_comparison_fit":"2025 H2","test":"2026 Jan-Sep"},
             counts={s:{"races":len(d["sizes"]),"runners":len(d["W"])} for s,d in m.items()},
             limits=["Historical reconstructed V4 47 inputs and frozen sports/context/DQ coefficients, not live sidecar replay.",
                     "V4 reference adverse heads are newly calibrated on frozen V4 winning and DQ score plus field size; V4 does not itself output last-place probabilities.",
                     "Conditional tail only among classified; other/unclassified excluded; no automatic promotion. 2026 previously inspected, intervals unadjusted, day clustering omits horse recurrence.",
                     "Opinion retrospective not universally proven prestart; opinion variant sensitivity only, never production eligibility. Training and validation reused by frozen V4; not independent prospective test."],
             model_fit_params=fitparams,transform={"mean":mu.tolist(),"scale":sd.tolist()},production_changed=False)
    save("janus_phase3.json",out);stage("COMPLETED",winner=winner)
if __name__=="__main__":main()
