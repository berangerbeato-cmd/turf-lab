"""METAMORPHOSE: isolated chronological residual change research."""
import argparse,gc,json,math
from collections import defaultdict,deque,Counter
from itertools import groupby
from pathlib import Path
import numpy as np
from scripts.symbiosis_research import reference,pred,read,sha,CUTS,fit_sport,rebuild,read_raw,scalar_features,active,probabilities,dq_label,identity
from scripts.v4_full50_research import dq_fit,dq_new,context,tilt,fit_tilt,calibrate_temperature,fit_context_temperatures,temper
from turf_lab.full_history_evaluation import score,paired,chronological
ROOT=Path("reports/metamorphose")
def save(name,obj):
    (ROOT/name).write_text(json.dumps(obj,indent=2,allow_nan=False)+"\n")
def change(hist):
    if len(hist)<6:return None
    h=list(hist);a=h[-3:];b=h[:-3];n=1/(1/3+1/len(b))
    return float((np.mean(a)-np.mean(b))*n/(n+3))
def build(order,records,ref,policy):
    bases={}
    for start in CUTS[:-1]:
        subset=[r for r in order["train"] if r["date"]<start]
        assert max(r["date"] for r in subset)<start
        bases[start]=fit_sport(subset,policy["winner_l2"],policy["winner_iterations"],policy["winner_learning_rate"])
        print("METAMORPHOSE_OOF",start,len(subset),flush=True)
    bases[CUTS[-1]]=ref["winner"]["model"]
    byid={r["race_id"]:r for r in records};hist=defaultdict(lambda:deque(maxlen=11))
    features={};coverage=defaultdict(Counter)
    rows=sorted([r for a in order.values() for r in a],key=lambda r:(r["date"],r["race_id"]))
    for day,iterator in groupby(rows,key=lambda r:r["date"]):
        batch=list(iterator);updates=[];c=coverage[day[:4]]
        block=next((x for x in reversed(CUTS) if x<=day),None)
        for r in batch:
            rid=r["race_id"];hs=active(r);n=len(hs)
            c["races"]+=1;c["runners"]+=n
            p=probabilities(r,bases[block]) if block else None
            if p is not None:
                a=np.array([p[h["number"]] for h in hs])
                expected=(np.sum(a[:,None]/(a[:,None]+a[None,:]),axis=1)-.5)/(n-1)
            raw={v["numPmu"]:v for v in byid[rid]["participants"]}
            for i,h in enumerate(hs):
                key=(rid,h["number"]);horse=h["horse_id"];v=raw[h["number"]]
                if identity(v)!=horse:raise ValueError("Identity mismatch")
                f=change(hist[horse]);features[key]=f
                c["known"]+=f is not None
                if f is not None:
                    c["positive"]+=f>0;c["negative"]+=f<0
                label=dq_label(v);rank=v.get("ordreArrivee")
                obs=0. if label==1 else (n-rank)/(n-1) if label==0 and type(rank)==int and 1<=rank<=n else None
                if p is not None and obs is not None:
                    updates.append((horse,float(obs-expected[i])));c["residual_known"]+=1
        for horse,y in updates:hist[horse].append(y)
    return features,{k:dict(v) for k,v in coverage.items()}
def corr(rows,features):
    matrix=[];target=[]
    for r in rows:
        for h in active(r):
            f=features[r["race_id"],h["number"]]
            if f is not None:
                target.append(f);matrix.append([np.nan if v is None else v for v in h["features"]])
    x=np.array(matrix);y=np.array(target);out=[]
    for i in range(50):
        m=np.isfinite(x[:,i]);a=x[m,i];b=y[m]
        val=float(np.corrcoef(a,b)[0,1]) if len(a)>2 and np.std(a)>0 and np.std(b)>0 else None
        out.append({"feature_index_zero_based":i,"pearson":val,"n":int(m.sum())})
    return sorted(out,key=lambda a:abs(a["pearson"] or 0),reverse=True)
def main():
    if (ROOT/"RESULTS.json").exists():raise ValueError("Already complete; no overwrite")
    lock,ref=reference();order,records,manifest=rebuild()
    assert {k:v["sha256"] for k,v in manifest["splits"].items()}==lock["dataset_hashes"]
    chronological(order["train"],order["validation"],order["test"])
    raw=read_raw(records);scalar_features(order,raw);del raw;gc.collect()
    early=[r for r in order["validation"] if r["date"]<"2025-07-01"]
    periods={"2025_H2":[r for r in order["validation"] if r["date"]>="2025-07-01"],"2026_Jan_Sep":order["test"]}
    old=read("reports/dormant_data/FULL50_results.json");base={}
    for k,rows in periods.items():
        p=pred(rows,ref);base[k]=p
        assert abs(score(rows,p)["overall"]["log_loss"]-old["evaluation"][k]["winner_50_integrated"]["log_loss"])<1e-10
    print("METAMORPHOSE_REFERENCE_REPRODUCED",flush=True)
    policy=read("config/v4_multifeature_training.json")
    features,coverage=build(order,records,ref,policy)
    save("coverage.json",coverage);print("METAMORPHOSE_COVERAGE",json.dumps(coverage),flush=True)
    correlations={k:corr(rows,features) for k,rows in order.items()}
    save("correlations.json",correlations)
    for rows in order.values():
        for r in rows:
            for h in r["runners"]:
                h["features"]=list(h["features"])+[features.get((r["race_id"],h["number"]))]
    del features;gc.collect()
    train=order["train"]
    w=fit_sport(train,policy["winner_l2"],policy["winner_iterations"],policy["winner_learning_rate"])
    assert len(w["transform"]["mean"])==51
    t=calibrate_temperature(early,[probabilities(r,w) for r in early])
    print("METAMORPHOSE_WINNER51_FIT",t,flush=True)
    d=dq_fit(train,{r["race_id"]:r for r in records},w["transform"]);d["features"]=51
    print("METAMORPHOSE_DQ51_FIT",flush=True)
    p=temper(early,[probabilities(r,w) for r in early],t)
    ctx=fit_context_temperatures(early,p);c=fit_tilt(early,context(early,p,ctx),dq_new(early,d))
    model={"winner":{"model":w,"temperature":t},"dq":d,"context":{"context":ctx,"dq_tilt":c}}
    result={};gains={}
    for k,rows in periods.items():
        q=pred(rows,model);a=score(rows,base[k]);b=score(rows,q)
        gains[k]=(a["overall"]["log_loss"]-b["overall"]["log_loss"])/a["overall"]["log_loss"]
        result[k]={"Full50":a["overall"],"METAMORPHOSE51":b["overall"],
          "monthly":{m:{"Full50":v["log_loss"],"METAMORPHOSE51":b["by_month"][m]["log_loss"]} for m,v in a["by_month"].items()},
          "paired":paired(rows,base[k],q,repetitions=2000)}
    test=result["2026_Jan_Sep"];ci=test["paired"]["metrics"]["log_loss"]["interval_95"]
    de=test["METAMORPHOSE51"]["runner_ece"]-test["Full50"]["runner_ece"]
    passed=min(gains.values())>=.001 and ci[1]<0 and de<=.001
    decision="REVIEW_CANDIDATE" if passed else "NO_ACTIVATION"
    out={"status":"COMPLETE","reference_reproduced":True,"reference_hash":sha("models/v4_full50_research/frozen.json"),"coverage":coverage,"evaluation":result,
         "gates":{"relative_gain":gains,"test_ci95":ci,"delta_ece":de,"pass":bool(passed)},"decision":decision,
         "max_abs_correlation":{k:v[0] for k,v in correlations.items()},
         "train_races":len(train),"calibration_races":len(early),
         "limits":["Refit of winner, DQ and context only; no ordered ranking model.","Retrospective splits previously inspected; not prospective confirmation.","State from observed archive only; not necessarily complete career and not medical diagnosis.","Week bootstrap does not fully capture cross-week horse dependence."]}
    save("RESULTS.json",out)
    lines=["# METAMORPHOSE — résultats","",decision,"","| Période | Modèle | Log loss | Brier | ECE | Top1 |","|---|---|---:|---:|---:|---:|"]
    for k,v in result.items():
        for m in ("Full50","METAMORPHOSE51"):
            o=v[m];lines.append(f"| {k} | {m} | {o['log_loss']:.6f} | {o['brier_multiclass']:.6f} | {o['runner_ece']:.6f} | {o['top1_accuracy']:.2%} |")
    lines+=["","## Gates","","```json",json.dumps(out["gates"],indent=2),"```","","## Couverture et redondance","```json",json.dumps({"coverage":coverage,"max_abs_correlation":out["max_abs_correlation"]},indent=2),"```","","## Limites"]+["- "+v for v in out["limits"]]
    (ROOT/"RESULTS.md").write_text("\n".join(lines)+"\n")
    print("METAMORPHOSE_COMPLETE",json.dumps(out["gates"]),flush=True)
def selftest():
    assert change([0.]*5) is None
    assert change([0.]*6)==0.
    assert abs(change([0.]*3+[1.]*3)-1/3)<1e-12
    assert abs(change([1.]*3+[0.]*3)+1/3)<1e-12
    assert change([0.]*8+[1.]*3)>change([0.]*3+[1.]*3)
    reference();print("METAMORPHOSE_SELFTEST_OK",flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true")
    if p.parse_args().self_test:selftest()
    else:main()
