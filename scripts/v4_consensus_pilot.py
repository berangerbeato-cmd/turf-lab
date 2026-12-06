"""Isolated, research-only pilot: V4 plus individual V5 corrections, no tuning."""
import gc
import math
import sys
from collections import defaultdict
from statistics import mean
import numpy as np
from turf_lab.evidence import dump
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.available_history_operational import verify_active
from turf_lab.pilot import active, probabilities
from turf_lab.full_history_evaluation import temper
from turf_lab.stage_ranking import strengths
from scripts.analyze_v4_errors import OUT, read, softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.operational_topk import best_set, weights
from scripts.v5_consolidation_research import aligned, compare
from scripts.v5_experimental_validation import load_synergy
from scripts.v5_equipment_neptune_final import load_equipment, equipment_delta
import scripts.v4_q4_historical_control as q4
import scripts.v4_interactions_lot1 as l1
import scripts.v4_dynamics_genesis_lot2 as l2
import scripts.v4_equipment_research as eq
import scripts.v4_synergy_superposition_lot3 as l3
import scripts.v4_contextual_elo as ce

DEST=OUT/"v4_consensus_pilot"
NAMES=("baseline","v4_n","v4_g","v4_s","v4_f","v5_formula","consensus")
RANK_NAMES=("baseline","v4_n","v4_s","v5_formula","consensus")
PROTOCOL={"status":"RESEARCH_ONLY","period":"2026-10-01 to 2026-11-21",
 "winner_consensus":"equal probability average of V4-N/G/F; V3 and V4/V5 references not votes",
 "rank_consensus":"equal centered stage-score average of V4-N/S; no double counting of unchanged heads",
 "neptune":"historical cutoff Oct 1; rank-pair 1, maximum 1000 iterations; convergence required",
 "v5_formula":"current prospective head composition, historical NEPTUNE fit instead of December frozen graph",
 "v3":"frozen 42-feature winner model; no synthetic ranking head",
 "limitations":["Reused historical check period, exploratory only, not prospective validation",
 "Current official declarations reconstructed from archives; availability at prestart not guaranteed",
 "No original individual history repair for this period; archive-only same data for all models",
 "No profitability or recommendation inference; one-slot coverage is descriptive only"],
 "recommendations_allowed":False,"no_automatic_promotion":True}

def heads(r,h,g,syn,dw):
    w,s=r["win"],r["stage"]
    d={"baseline":(r["base"],s),"v4_n":(softmax(w+h),s+h),
       "v4_g":(softmax(w+g),s),"v4_s":(r["base"],s+syn),
       "v4_f":(softmax(w+dw),s),"v5_formula":(softmax(w+h+g+dw),s+h+syn)}
    d["consensus"]=(np.mean([d[k][0] for k in ("v4_n","v4_g","v4_f")],axis=0),
                    np.mean([d[k][1] for k in ("v4_n","v4_s")],axis=0))
    for p,stage in d.values():
        if not np.isfinite(p).all() or not np.isfinite(stage).all() or np.any(p<=0) or not np.isclose(p.sum(),1):
            raise ValueError("Invalid prediction")
    return d

def predict(r,d,bundle):
    nums=r["numbers"];out={};sets={};cache={}
    for name,(p,s) in d.items():
        key=s.tobytes()
        if key not in cache:
            w=weights(s.tolist())
            combos={k:{nums[i] for i in best_set(w,k)[0]} for k in (3,4)}
            ix,_=joint_best(strengths(s,[1]*5),bundle["quinte"]["shortlist_limit"])
            combos[5]={nums[i] for i in ix}
            cache[key]=combos
        sets[name]=cache[key]
        out[name]={"p":p.tolist(),"stage":s.tolist(),"top5":sorted(sets[name][5])}
    return {"numbers":nums,"predictions":out},sets

def score_v3(row,model,temp,truth,nums):
    frame={**row,"runners":[{**h,"features":h["features"][:42]} for h in row["runners"]]}
    if len(model["transform"]["mean"])!=42:raise ValueError("V3 feature width")
    p=temper([frame],[probabilities(frame,model)],temp)[0]
    if {n for n,v in p.items() if v>0}!=set(nums):raise ValueError("V3 field mismatch")
    vals=np.array([p[n] for n in nums]);i=nums.index(truth[0])
    return {"winner_logloss":-math.log(max(1e-300,vals[i])),
            "winner_brier":float(sum((v-int(j==i))**2 for j,v in enumerate(vals))),
            "winner_top1":int(nums[int(np.argmax(vals))]==truth[0])}

def divergence(sets,truth):
    result={}
    for k in (3,4,5):
        group=[sets[n][k] for n in ("baseline","v4_n","v4_s","v5_formula")]
        common=set.intersection(*group);union=set.union(*group);actual=set(truth[:k])
        cls="unanimous" if len(common)==k else "one_slot" if len(common)==k-1 and len(union)==k+1 else "wide"
        result[str(k)]={"category":cls,"consensus_exact":int(sets["consensus"][k]==actual),
          "union_covers":int(actual<=union),"common_all_correct":int(common<=actual),
          "both_alternatives_cover":int(cls=="one_slot" and common<=actual<=union)}
    return result

def run():
    q4.DEST=DEST/"reconstruction"
    records,targets=q4.load()
    # Match established Q4 historical cohort, with no selection by performance.
    objects,lock=frozen();activation,bundle,_=activated()
    _,synergy=load_synergy(lock);equipment=load_equipment(lock)
    v3policy,temp=verify_active();v3model=read(v3policy["model_file"])
    a,fits=l1.snapshots(records,targets,fit_specs={"neptune":(1,1000,False)},boundaries=(q4.START,))
    if len(fits)!=1 or fits[0]["status"]!="CONVERGED":raise ValueError("NEPTUNE convergence required")
    dump(DEST/"fit_audit.json",fits)
    for v in a.values():
        for k in ("recent","distance","venue","edges","support"):v.pop(k,None)
    gc.collect()
    b,lineage=l2.snapshots(records,targets)
    for v in b.values():
        v["signals"]={"genesis_sparse":v["signals"]["genesis_sparse"]}
        for k in ("edges","counts","support"):v.pop(k,None)
    gc.collect()
    e,equipment_audit=eq.snapshots(records,targets)
    rows=q4.frames(records,targets);del records;gc.collect()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];truth=targets[rid]
        r=l3.pack(row,truth,objects,activation,bundle)
        aa,bb,ee=a.pop(rid),b.pop(rid),e.pop(rid)
        ia=aligned(r,row,aa);ib=aligned(r,row,bb);ie=aligned(r,row,ee)
        mat=np.asarray(aa["neptune"])[np.ix_(ia,ia)]
        count=np.asarray(aa["counts"])[np.ix_(ia,ia)]
        if not np.allclose(mat[count>0],0) or not np.allclose(mat,-mat.T):raise ValueError("NEPTUNE parity")
        h=mat.sum(axis=1)/max(1,len(ia)-1)
        g=ce.center(np.asarray(bb["signals"]["genesis_sparse"])[ib])
        x=l3.normalize(l3.design(r["raw"]),np.asarray(synergy["mean"]),np.asarray(synergy["scale"]))
        syn=l3.adjust(r["stage"],x,synergy["models"]["rank"]["synergy64"])-r["stage"]
        ex=(np.asarray(ee["x"])[ie]-np.asarray(equipment["mean"]))/np.asarray(equipment["scale"])
        dw,_=equipment_delta(r,ex,equipment,"all")
        pred,sets=predict(r,heads(r,h,g,syn,dw),bundle)
        metrics=ce.metrics(pred,truth)
        for name in NAMES:
            for k in (3,4,5):
                metrics[name][f"top{k}_exact"]=int(sets[name][k]==set(truth[:k]))
                metrics[name][f"top{k}_overlap"]=len(sets[name][k]&set(truth[:k]))
        metrics["v3"]=score_v3(row,v3model,temp,truth,r["numbers"])
        scored.append({"race_id":rid,"metrics":metrics,"divergence":divergence(sets,truth)})
        if (i+1)%100==0:print("Consensus pilot evaluated",i+1,flush=True)
    if len(scored)!=len(targets):raise ValueError("Missing race")
    results={}
    for name in NAMES:
        results[name]=compare(scored,name,"baseline")
        for k in (3,4,5):
            for metric in ("exact","overlap"):
                key=f"top{k}_{metric}"
                results[name][key+"_rate" if metric=="exact" else key]=mean(r["metrics"][name][key] for r in scored)
    results["v3"]={k:mean(r["metrics"]["v3"][k] for r in scored) for k in ("winner_logloss","winner_brier","winner_top1")}
    results["v3"]["winner_top1_rate"]=results["v3"].pop("winner_top1")
    for name in NAMES:results[name]["winner_top1_rate"]=results[name]["winner_top1"]/len(scored)
    classes={}
    for k in ("3","4","5"):
        groups=defaultdict(list)
        for r in scored:
            d=r["divergence"][k];groups[d["category"]].append(d)
        classes[k]={key:{"races":len(v),**{metric:mean(x[metric] for x in v) for metric in
            ("consensus_exact","union_covers","common_all_correct","both_alternatives_cover")}} for key,v in groups.items()}
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"models":results,
         "divergence":classes,"neptune_fits":fits,"v4_model_hashes":lock["three_new_models_sha256"],
         "v3_model_hash":v3policy["files_sha256"][v3policy["model_file"]],
         "model_modified":False,"recommendations_allowed":False})
    print("Consensus pilot complete",len(scored),flush=True)

def self_test():
    w=np.linspace(-.5,.5,7);s=np.tile(w,(5,1));h=w*.1;g=-h;syn=np.tile(h*.2,(5,1));dw=h*.3
    r={"numbers":list(range(7)),"win":w,"stage":s,"base":softmax(w)}
    d=heads(r,h,g,syn,dw)
    assert set(d)==set(NAMES)
    assert np.allclose(d["v5_formula"][0],softmax(w+h+g+dw))
    assert np.allclose(d["v5_formula"][1],s+h+syn)
    assert np.array_equal(d["v4_g"][1],s)
    assert np.array_equal(d["v4_f"][1],s)
    assert np.array_equal(d["v4_s"][0],r["base"])
    pred,sets=predict(r,d,{"quinte":{"shortlist_limit":7}})
    assert all(len(v[k])==k for v in sets.values() for k in (3,4,5))
    assert len(divergence(sets,[0,1,2,3,4]))==3
    print("Consensus composition and TopK tests passed",flush=True)

if __name__=="__main__":
    self_test() if "--self-test" in sys.argv else run()
