"""Prospective independent consensus experiment; never modifies active V5 or betting policy."""
from scripts.v5_prospective import *
import scripts.v5_prospective as reference
from scripts.operational_topk import weights
from turf_lab.stage_ranking import greedy
from itertools import combinations

ROOT=Path("reports/v4_consensus_prospective")
FORECASTS=ROOT/"forecasts"
START="2026-12-07"
END="2027-03-22"
VERSION="v4_consensus_prospective_1"
TARGET=200
PROTOCOL={"version":VERSION,"start":START,"end":END,"target":TARGET,
 "winner_consensus":"equal mean V4-N/G/F probabilities",
 "rank_consensus":"equal mean V4-N/S centered stage scores",
 "divergence":"V4, V4-N, V4-S, V5 sets; exactly k-1 shared and k+1 in union",
 "primary":"single-set exact accuracy; on one-slot subset compare two distinct sets under A/B/C",
 "A":"V5 first set; second highest model set if one-slot",
 "B":"consensus first set; second highest model set if one-slot",
 "C":"V5 first set; other shared-base alternative if one-slot; otherwise V5 only",
 "matching":"V5 reference formula executed prestart; compare against independent V5 archive whenever available (original cohort separately stops at 200)",
 "research_only":True,"recommendations_allowed":False,
 "limitations":["No odds, stakes or profitability inference","First 200 verified distinct races from future captures; checkpoints descriptive","Git archive timestamps are runner-clock evidence"]}

def output_path(rid):
    return FORECASTS/rid[:10]/(rid.split("_")[1]+".json")

def ranked_sets(stage,k,limit):
    """Exact unordered subset DP; Top5 uses the same shortlist as frozen V5."""
    w=np.asarray(weights(stage.tolist()));n=w.shape[1]
    shortlist=set(range(n))
    if k==5:
        g=greedy(w,5)
        aggregate=sorted(range(n),key=lambda j:(-sum(w[t,j]/w[t].sum() for t in range(5)),j))
        shortlist=set(aggregate[:limit])|set(g)
    states={0:1.}
    for t in range(k):
        nxt=defaultdict(float)
        for mask,mass in states.items():
            rem=[j for j in range(n) if not mask>>j&1]
            den=sum(w[t,j] for j in rem)
            for j in rem:
                if j in shortlist:nxt[mask|1<<j]+=mass*w[t,j]/den
        states=nxt
    sel=lambda m:tuple(j for j in range(n) if m>>j&1)
    order=sorted(states,key=lambda m:(-states[m],sel(m)))
    return [sel(m) for m in order[:2]]

def compose_pilot(r,row,a,b,e,synergy,equipment,bundle,saved):
    original=reference.compose(r,row,a,b,e,synergy,equipment,bundle,saved)
    ia=aligned(r,row,a);ib=aligned(r,row,b);ie=aligned(r,row,e);n=len(ia)
    mat=np.asarray(a["latent"])[np.ix_(ia,ia)]
    h=mat.sum(axis=1)/max(1,n-1)
    g=ce.center(np.asarray(b["signals"]["genesis_sparse"])[ib])
    x=l3.normalize(l3.design(r["raw"]),np.asarray(synergy["mean"]),np.asarray(synergy["scale"]))
    syn=l3.adjust(r["stage"],x,synergy["models"]["rank"]["synergy64"])-r["stage"]
    ex=(np.asarray(e["x"])[ie]-np.asarray(equipment["mean"]))/np.asarray(equipment["scale"])
    dw,_=equipment_delta(r,ex,equipment,"all")
    w=r["win"];s=r["stage"];nums=r["numbers"]
    pc=np.mean([softmax(w+h),softmax(w+g),softmax(w+dw)],axis=0)
    sc=np.mean([s+h,s+syn],axis=0)
    limit=bundle["quinte"]["shortlist_limit"]
    if not np.isfinite(sc).all() or not np.isclose(pc.sum(),1) or np.any(pc<=0):raise ValueError("Invalid consensus")
    if not np.allclose(original["predictions"]["v5"]["p"],softmax(w+h+g+dw),atol=1e-12,rtol=0):raise ValueError("V5 winner parity")
    if not np.allclose(original["predictions"]["v5"]["stage"],s+h+syn,atol=1e-12,rtol=0):raise ValueError("V5 rank parity")
    sb=np.asarray(original["predictions"]["v5"]["stage"])
    allsets={}
    for k in (3,4,5):
        choices={name:[sorted(nums[j] for j in q) for q in ranked_sets(st,k,limit)]
            for name,st in (("base",s),("neptune",s+h),("synergy",s+syn),("A",sb),("B",sc))}
        if k==5 and (choices["A"][0]!=sorted(original["predictions"]["v5"]["top5"]) or choices["base"][0]!=sorted(saved["top5"]["numbers"])):
            raise ValueError("Top5 frozen parity")
        group=[set(choices[name][0]) for name in ("base","neptune","synergy","A")]
        common=set.intersection(*group);union=set.union(*group)
        single=len(common)==k-1 and len(union)==k+1
        if single:
            if len(choices["A"])!=2 or len(choices["B"])!=2:raise ValueError("Missing second distinct candidate")
            other=sorted(common|(union-set(choices["A"][0])))
            if len(other)!=k or other==choices["A"][0]:raise ValueError("Invalid one-slot alternative")
            A=choices["A"];B=choices["B"];C=[A[0],other]
        else:
            A=choices["A"][:1];B=choices["B"][:1];C=A
        if len(A)!=len(B) or len(A)!=len(C):raise ValueError("Unequal coverage budget")
        if any(len({tuple(q) for q in z})!=len(z) for z in (A,B,C)):raise ValueError("Duplicate candidate")
        allsets[str(k)]={"one_slot":single,"shared":len(common),"union":len(union),"A":A,"B":B,"C":C}
    original["predictions"]["consensus"]={"p":pc.tolist(),"stage":sc.tolist(),"top5":allsets["5"]["B"][0]}
    original["comparison"]=allsets
    return original

def capture():
    c=config();day=now().astimezone(ZoneInfo("Europe/Paris")).date().isoformat()
    if not START<=day<=END:return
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
            pred=compose_pilot(r,row,a[rid],b[rid],e[rid],synergy,equipment,bundle,saved)
            finished=now()
            if finished>=stamp(original["scheduled_start"]):raise ValueError("Late V5 forecast")
            dest=output_path(rid)
            if dest.exists():raise ValueError("Immutable forecast exists")
            dump(dest,{"version":VERSION,"pilot_sha256":sha(__file__),"race_id":rid,"status":"PRESTART_SHADOW","generated_at":finished.isoformat(),
                "scheduled_start":original["scheduled_start"],"source":str(p),"source_sha256":evidence(p),
                "history_sha256":history_sha,"protocol_sha256":sha(CONFIG),"factor_sha256":lock["factor_sha256"],
                "graph_lock_sha256":sha(LOCK),"research_only":True,"recommendations_allowed":False,**pred})
            created.append(rid)
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as err:skips.append({"source":str(p),"reason":str(err)})
    dump(ROOT/"capture_status.json",{"date":day,"checked_at":now().isoformat(),"new":len(created),"created":created,"skipped":skips})
    print("Consensus new",created,"skips",skips,flush=True)


def analyze(f,truth):
    result={"winner_A":int(f["numbers"][int(np.argmax(f["predictions"]["v5"]["p"]))]==truth[0]),
            "winner_B":int(f["numbers"][int(np.argmax(f["predictions"]["consensus"]["p"]))]==truth[0]),
            "metrics":ce.metrics(f,truth),"coverage":{}}
    for k in (3,4,5):
        c=f["comparison"][str(k)];actual=set(truth[:k])
        v={"one_slot":c["one_slot"],"candidate_count":len(c["A"])}
        if v["candidate_count"]!=(2 if c["one_slot"] else 1):raise ValueError("Budget protocol")
        for arm in "ABC":
            if len(c[arm])!=v["candidate_count"]:raise ValueError("Unequal count")
            v[arm+"_single"]=int(set(c[arm][0])==actual)
            v[arm+"_coverage"]=int(any(set(z)==actual for z in c[arm]))
        result["coverage"][str(k)]=v
    return result

def summary(rows):
    if not rows:return {}
    out={"races":len(rows),"winner":{"A":mean(r["winner_A"] for r in rows),"B":mean(r["winner_B"] for r in rows)},
          "probability_metrics":{m:compare(rows,m,"v5") for m in ("v5","consensus")},"coverage":{}}
    for k in ("3","4","5"):
        entries=[r["coverage"][k] for r in rows]
        out["coverage"][k]={}
        for key,group in (("all",entries),("one_slot",[r for r in entries if r["one_slot"]]),("other",[r for r in entries if not r["one_slot"]])):
            if not group:continue
            out["coverage"][k][key]={"races":len(group),"candidates_per_arm":sum(r["candidate_count"] for r in group),
              **{arm:{"single_exact":sum(r[arm+"_single"] for r in group),"covered":sum(r[arm+"_coverage"] for r in group)} for arm in "ABC"}}
    return out

def score():
    _,_,lock=load_factors();history=History();cache={};scored=[];pending=[];invalid=[]
    for path in sorted(FORECASTS.glob("*/*.json")):
        try:
            f=read(path);rid=f["race_id"];day=rid[:10];src=Path(f["source"])
            if output_path(rid)!=path or not START<=day<=END or f["version"]!=VERSION or f["pilot_sha256"]!=sha(__file__) or f["status"]!="PRESTART_SHADOW" or f["recommendations_allowed"] is not False or f["protocol_sha256"]!=sha(CONFIG) or f["factor_sha256"]!=lock["factor_sha256"] or f["graph_lock_sha256"]!=sha(LOCK) or f["source_sha256"]!=evidence(src):raise ValueError("Frozen evidence changed")
            saved,original,p4,_=confirm(src);generated=stamp(f["generated_at"]);start=stamp(original["scheduled_start"]);committed=archived_at(path)
            if not archived_at(LOCK)<=stamp(saved["generated_at"])<=generated<=committed<start or f["scheduled_start"]!=original["scheduled_start"] or f["history_sha256"]!=original["history_sha256"] or rid!=original["race_id"]:raise ValueError("Late or mismatched archive")
            ref=reference.output_path(rid);refat=committed;parity="FROZEN_FORMULA_PRESTART"
            if ref.exists():
                q=read(ref);refat=archived_at(ref)
                if not stamp(q["generated_at"])<=refat<start or q["race_id"]!=rid or q["source_sha256"]!=f["source_sha256"] or q["history_sha256"]!=f["history_sha256"] or q["factor_sha256"]!=f["factor_sha256"] or q["protocol_sha256"]!=f["protocol_sha256"] or q["graph_lock_sha256"]!=f["graph_lock_sha256"] or q["numbers"]!=f["numbers"] or q["status"]!="PRESTART_SHADOW" or q["recommendations_allowed"] is not False:raise ValueError("Independent V5 provenance mismatch")
                for key in ("p","stage"):
                    if not np.allclose(q["predictions"]["v5"][key],f["predictions"]["v5"][key],atol=1e-12,rtol=0):raise ValueError("Independent V5 prediction mismatch")
                if set(q["predictions"]["v5"]["top5"])!=set(f["predictions"]["v5"]["top5"]):raise ValueError("Independent top5 mismatch")
                parity="MATCHED_INDEPENDENT_V5"
            if day not in cache:cache[day]=history.day(day)
            timing={};truth,status=verified_top5(cache[day],original,max(committed,refat).isoformat(),timing)
            if truth is None:pending.append({"race_id":rid,"status":status});continue
            scored.append({"race_id":rid,"official_status":status,"archive_time":committed.isoformat(),"v5_reference_parity":parity,**analyze(f,truth)})
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as err:invalid.append({"source":str(path),"error":str(err)})
    scored.sort(key=lambda r:r["race_id"]);primary=scored[:TARGET]
    missing=[str(p) for p in SOURCE.glob("*/*/v4_integrated.json") if START<=p.parent.parent.name<=END and not output_path(read(p)["race_id"]).exists()]
    dump(ROOT/"summary.json",{"protocol":PROTOCOL,"checked_at":now().isoformat(),"target":TARGET,
      "captures":len(list(FORECASTS.glob("*/*.json"))),"verified_pairs":len(primary),"pending":pending,"invalid":invalid,"missing_captures":missing,
      "reference_parity":dict(Counter(r["v5_reference_parity"] for r in primary)),"current_metrics":summary(primary),"checkpoints":{str(n):summary(primary[:n]) for n in (50,100,200) if len(primary)>=n},
      "scored":primary,"validation_ready":len(primary)>=TARGET,"recommendations_allowed":False})
    print("Consensus verified",len(primary),"of",TARGET,flush=True)

def self_test():
    w=np.tile(np.linspace(-1,1,6),(5,1))
    for k in (3,4,5):
        out=ranked_sets(w,k,6)
        assert len(out)==2 and out[0]!=out[1] and len(out[0])==k
        if k==5:assert tuple(joint_best(strengths(w,[1]*5),6)[0])==out[0]
    print("Prospective DP tests passed",flush=True)

if __name__=="__main__":
    {"capture":capture,"score":score,"self-test":self_test}[__import__("sys").argv[1]]()
