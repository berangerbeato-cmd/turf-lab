"""Research-only CIF: prior pairwise residual graph and field-level Hodge decomposition.
No model/cohort modifications; no odds or wagering inference.
"""
import gc
import math
from collections import defaultdict,Counter
from itertools import groupby
from statistics import mean
import numpy as np
from turf_lab.month_history import identity
from turf_lab.pilot import active,vector
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import predict_dq,apply_context
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_opposition import paired_interval
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.v4_elo_chronology_audit import classified
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4

DEST=OUT/"competitive_interaction_field"
START="2026-01-01"
SPLIT="2026-07-01"
SECOND="2026-10-01"
NAMES=("baseline","linear_pair","field_full","field_gradient","field_cycle")
PROTOCOL={"version":"competitive_interaction_field_1",
 "source":"same verified archives as fixed historical controls",
 "periods":[[START,"2026-06-30"],[SPLIT,"2026-09-30"],[SECOND,"2026-11-21"]],
 "graph":"horse identities; earlier classified pair outcomes minus contemporaneous global Elo expectation",
 "edge":"4*sum(residual)/(count+5); antisymmetric, absent edge zero; count weighted least squares on observed target graph",
 "decomposition":"weighted projection of observed edges on node potential differences; remaining circulation divergence-free in weighted inner product",
 "field":"mean over opponents of change in pairwise log-sigmoid probability after adding edge correction; add to baseline log score and renormalize; repeat for each rank stage",
 "controls":"unmodified V4, direct linear mean edge correction, nonlinear full graph, gradient-only graph, cycle-only graph",
 "primary":"field_cycle","primary_endpoint":"paired winner logloss; ordered logloss secondary",
 "k":32,"scale":400,"edge_prior":5,"coefficient":1.0,
 "same_day_isolation":True,"no_fit_no_tuning":True,"research_only":True,"no_automatic_promotion":True,
 "limitations":["Historical 2026 targets previously examined, not independent validation.",
 "Archive-only reconstructed declarations and feature timing may differ from live prestart evidence.",
 "Pair residuals are associations, not proof of causal horse-to-horse interaction.",
 "Only observed past co-races provide edges; sparse pairs, changing form, trainer and race selection can produce apparent cycles.",
 "Hodge decomposition is restricted to the current field graph, not the global population graph; absent edges are not inferred.",
 "Field score is a fixed heuristic, not a generative simulation of race dynamics or exact joint tournament probability.",
 "Frozen DQ and context modules retained; no odds, profitability or promotion."]}

def snapshot(records,targets):
    ratings=defaultdict(float);edges={};out={}
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        dg=defaultdict(float);ds=defaultdict(float);dn=Counter()
        for race in iterator:
            rid=race["race_id"]
            ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps]
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate horse")
            g=np.array([ratings[h] for h in ids],float)
            if rid in targets:
                n=len(ids);mat=np.zeros((n,n));count=np.zeros((n,n),dtype=int)
                for i in range(n):
                    for j in range(i+1,n):
                        a,b=ids[i],ids[j];key=(a,b) if a<b else (b,a)
                        s,k=edges.get(key,(0.,0))
                        count[i,j]=count[j,i]=k
                        mat[i,j]=(1. if a<b else -1.)*4.*s/(k+5.)
                        mat[j,i]=-mat[i,j]
                out[rid]={"numbers":nums,"identities":ids,"elo":(ce.center(g)/400.).tolist(),
                          "edges":mat.tolist(),"counts":count.tolist()}
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            residual=actual-ce.expected(g[take])
            update=32.*residual.sum(axis=1)/max(1,len(take)-1)
            for i,v in zip(take,update):dg[ids[i]]+=float(v)
            for i in range(len(take)):
                for j in range(i+1,len(take)):
                    a,b=ids[take[i]],ids[take[j]]
                    key=(a,b) if a<b else (b,a)
                    ds[key]+=float(residual[i,j])*(1. if a<b else -1.)
                    dn[key]+=1
        for h,v in dg.items():ratings[h]+=v
        for k,v in ds.items():
            s,n=edges.get(k,(0.,0));edges[k]=(s+v,n+dn[k])
    if set(out)!=set(targets):raise ValueError("Missing targets")
    return out

def decompose(edge,count):
    edge=np.asarray(edge,float);count=np.asarray(count,float);n=len(edge)
    if not np.allclose(edge,-edge.T) or not np.allclose(count,count.T) or np.any(count<0):
        raise ValueError("Invalid graph")
    i,j=np.where(np.triu(count>0,1))
    grad=np.zeros_like(edge);cycle=np.zeros_like(edge)
    if not len(i):
        return grad,cycle,{"pairs":n*(n-1)//2,"observed":0,"threeplus":0,"cycle_dimension":0,"cycle_energy_fraction":0.}
    b=np.zeros((len(i),n));b[np.arange(len(i)),i]=1.;b[np.arange(len(i)),j]=-1.
    y=edge[i,j];w=count[i,j];sw=np.sqrt(w)
    pot,_,rank,_=np.linalg.lstsq(b*sw[:,None],y*sw,rcond=None)
    g=b@pot;c=y-g
    if not np.allclose(b.T@(w*c),0.,atol=1e-8):raise ValueError("Weighted circulation invariant")
    grad[i,j]=g;grad[j,i]=-g;cycle[i,j]=c;cycle[j,i]=-c
    energy=float(np.dot(w,y*y))
    return grad,cycle,{"pairs":n*(n-1)//2,"observed":len(i),"threeplus":int(sum(w>=3)),
          "cycle_dimension":int(len(i)-rank),"cycle_energy_fraction":float(np.dot(w,c*c)/energy) if energy>1e-15 else 0.}

def field(logits,edge):
    logits=np.asarray(logits,float);edge=np.asarray(edge,float)
    diff=logits[:,None]-logits[None,:]
    delta=np.logaddexp(0.,-diff)-np.logaddexp(0.,-diff-edge)
    return logits+delta.sum(axis=1)/max(1,len(logits)-1)

def forecast(row,snap,objects,activation,bundle):
    hs=active(row);nums=[h["number"] for h in hs];idx=[snap["numbers"].index(n) for n in nums]
    if set(nums)!=set(snap["numbers"]) or any(h["horse_id"]!=snap["identities"][i] for h,i in zip(hs,idx)):
        raise ValueError("Runner identity mismatch")
    if not np.allclose([h["features"][5] for h in hs],np.asarray(snap["elo"])[idx],rtol=0,atol=1e-8):
        raise ValueError("Elo baseline mismatch")
    win=objects["winner"];rank=objects["ranking"]
    x=np.asarray([vector(h["features"],win["model"]["transform"]) for h in hs])
    rx=np.asarray([vector(h["features"],{"mean":rank["mean"],"scale":rank["scale"]}) for h in hs])
    ww=np.asarray(win["model"]["weights"])/win["temperature"]
    rw=np.asarray(rank["coefficients"])/np.asarray(rank["temperatures"])[:,None]
    p0=dict(zip(nums,softmax(x@ww).tolist()))
    p,_=apply_context(p0,row["venue"],row["start_type"],row["distance_m"],bundle["race_context"])
    dq=predict_dq([row],bundle["disqualification"])[row["race_id"]]
    p=residual_dq(p,dq,activation["coefficient"])
    base=np.array([p[n] for n in nums]);logp=np.log(np.maximum(base,1e-300))
    stage=rw@rx.T
    edge=np.asarray(snap["edges"])[np.ix_(idx,idx)];count=np.asarray(snap["counts"])[np.ix_(idx,idx)]
    grad,cycle,diagnostic=decompose(edge,count)
    def pack(winner,s):
        best,_=joint_best(strengths(s,[1]*5),bundle["quinte"]["shortlist_limit"])
        return {"p":winner.tolist(),"stage":s.tolist(),"top5":[nums[i] for i in best]}
    predictions={"baseline":pack(base,stage)}
    direct=edge.sum(axis=1)/max(1,len(nums)-1)
    predictions["linear_pair"]=pack(softmax(logp+direct),stage+direct[None,:])
    for name,e in [("field_full",edge),("field_gradient",grad),("field_cycle",cycle)]:
        predictions[name]=pack(softmax(field(logp,e)),np.array([field(s,e) for s in stage]))
    return {"numbers":nums,"predictions":predictions,"graph":diagnostic}

def report(rows):
    if not rows:return None
    result={}
    for name in NAMES:
        pp=[{"race_id":r["race_id"],"baseline":r["metrics"]["baseline"],"candidate":r["metrics"][name]} for r in rows]
        m=[r["candidate"] for r in pp]
        rank_pair=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["baseline"]["ordered_logloss"]},"candidate":{"winner_logloss":r["candidate"]["ordered_logloss"]}} for r in pp]
        result[name]={"winner_logloss":mean(x["winner_logloss"] for x in m),
         "winner_delta":mean(r["candidate"]["winner_logloss"]-r["baseline"]["winner_logloss"] for r in pp),
         "winner_delta_ci":paired_interval(pp),"winner_top1":sum(x["winner_top1"] for x in m),
         "ordered_logloss":mean(x["ordered_logloss"] for x in m),"ordered_delta_ci":paired_interval(rank_pair),
         "top5_overlap":mean(x["top5_overlap"] for x in m),"top5_exact":sum(x["top5_exact"] for x in m)}
    pairs=sum(r["graph"]["pairs"] for r in rows)
    return {"races":len(rows),"graph":{"pairs":pairs,
         "observed":sum(r["graph"]["observed"] for r in rows),
         "threeplus":sum(r["graph"]["threeplus"] for r in rows),
         "races_with_cycle":sum(r["graph"]["cycle_dimension"]>0 for r in rows),
         "mean_cycle_energy_fraction":mean(r["graph"]["cycle_energy_fraction"] for r in rows)},
         "metrics":result}

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction"
    records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if START<=r["date"]<SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    snaps=snapshot(records,targets)
    print("CIF temporal graph snapshots",len(snaps),flush=True)
    q4.START=START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];p=forecast(row,snaps[rid],objects,activation,bundle)
        scored.append({"race_id":rid,"graph":p["graph"],"metrics":ce.metrics(p,targets[rid])})
        if (i+1)%500==0:print("CIF evaluated",i+1,flush=True)
    a=[r for r in scored if r["race_id"][:10]<SPLIT]
    b=[r for r in scored if SPLIT<=r["race_id"][:10]<SECOND]
    c=[r for r in scored if r["race_id"] in q4_ids]
    expected=read(OUT/"specialization"/"summary.json")
    for rs,ref in [(a,expected["discovery"]["groups"]["all"]["baseline"]["winner_logloss"]),
                   (b,expected["check"]["groups"]["all"]["baseline"]["winner_logloss"]),
                   (c,read(OUT/"q4_historical_control"/"summary.json")["results"]["metrics"]["baseline"]["winner_logloss"])]:
        if not math.isclose(mean(r["metrics"]["baseline"]["winner_logloss"] for r in rs),ref,abs_tol=1e-8):
            raise ValueError("Historical baseline changed")
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"first_half":report(a),
          "third_quarter":report(b),"october_november":report(c),"model_modified":False,"promotion_allowed":False})
    print("CIF research complete",len(a),len(b),len(c),flush=True)

if __name__=="__main__":run()
