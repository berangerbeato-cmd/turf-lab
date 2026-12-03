"""Research-only cross-venue transfer of horse-specific directional aptitude.
No production model, source archive or scientific cohort changes.
"""
import gc
import math
from collections import Counter,defaultdict
from itertools import groupby
from statistics import mean
import numpy as np
from turf_lab.month_history import identity
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read
from scripts.analyze_v4_opposition import paired_interval
from scripts.v4_elo_chronology_audit import classified
import scripts.v4_q4_historical_control as q4
import scripts.v4_contextual_elo as ce
import scripts.v4_specialization_audit as sa

DEST=OUT/"track_family_transfer"
AXES=("other_venues","same_direction","direction_distance","direction_volume","same_venue")
NAMES=("baseline",)+AXES
DIRECTIONS={"CORDE_GAUCHE","CORDE_DROITE"}
PROTOCOL={"version":"track_family_transfer_1","primary":"same_direction",
 "periods":{"exploration":["2026-01-01","2026-06-30"],"chronological_check":["2026-07-01","2026-09-30"]},
 "family_definitions":{"same_direction":"same explicit left/right direction at OTHER venues",
 "direction_distance":"same direction and fixed distance band at OTHER venues",
 "direction_volume":"same direction and top-ten/other archive-volume group at OTHER venues"},
 "controls":["unchanged V4","all other venues regardless of direction","same venue only"],
 "volume_groups":"fixed using 2022-2025 race counts, not results",
 "signal":"prior classified pairwise residual relative to global Elo; normalized per race",
 "correction":"400 * residual_sum / (classified_count + 5), race-centered; missing evidence gives zero",
 "history":"only earlier days; target venue excluded from transfer corrections; no context inferred from track name",
 "no_fit_no_tuning":True,"no_automatic_promotion":True,"research_only":True,
 "limitations":["Historical 2026 periods previously studied; not independent prospective validation.",
 "Global Elo still includes all venues; only incremental context evidence excludes target venue.",
 "Conditional finish residual excludes disqualifications; existing frozen DQ module unchanged.",
 "Distance and volume are coarse proxy families, not verified geometry or permanent surface.",
 "Horse-specific residual is an exploratory correction at fixed scale, not a fully refitted Elo.",
 "No odds or profitability inference."]}

def keys(ctx,large):
    d=ctx.get("direction");v=ctx.get("venue");dist=ctx.get("distance")
    valid=d in DIRECTIONS
    group=("LARGE" if v in large else "OTHER") if v else None
    return {"other_venues":("ALL",),"same_direction":(d,) if valid else None,
            "direction_distance":(d,dist) if valid and dist else None,
            "direction_volume":(d,group) if valid and group else None,
            "same_venue":(v,) if v else None}

def snapshot(records,targets,contexts,large):
    global_rating=defaultdict(float)
    total=defaultdict(float);count=Counter();venue_total=defaultdict(float);venue_count=Counter()
    out={}
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        dg=defaultdict(float);dt=defaultdict(float);dc=Counter();dvt=defaultdict(float);dvc=Counter()
        for race in iterator:
            rid=race["race_id"];ctx=contexts[rid];venue=ctx.get("venue")
            ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps]
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate runner")
            g=np.array([global_rating[h] for h in ids],float);kk=keys(ctx,large)
            if rid in targets:
                if not ps:raise ValueError("Empty target")
                ratings={"baseline":(ce.center(g)/400.).tolist()};support={}
                for a,k in kk.items():
                    delta=[];ns=[]
                    for h in ids:
                        if k is None or venue is None:s=n=0
                        else:
                            base=(h,a,k);local=(h,a,k,venue)
                            if a=="same_venue":s=venue_total[local];n=venue_count[local]
                            else:s=total[base]-venue_total[local];n=count[base]-venue_count[local]
                        if n<0 or abs(s)>n+1e-8:raise ValueError("Transfer count invariant failed")
                        delta.append(400*s/(n+5.));ns.append(n)
                    ratings[a]=(ce.center(g+np.array(delta))/400.).tolist();support[a]=ns
                out[rid]={"numbers":nums,"identities":ids,"context":ctx,"ratings":ratings,"support":support}
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            observed=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            residual=(observed-ce.expected(g[take])).sum(axis=1)/max(1,len(take)-1)
            for i,res in zip(take,residual):
                h=ids[i];dg[h]+=32*float(res)
                if venue is None or len(take)<2:continue
                for a,k in kk.items():
                    if k is None:continue
                    base=(h,a,k);local=(h,a,k,venue)
                    dt[base]+=float(res);dc[base]+=1
                    dvt[local]+=float(res);dvc[local]+=1
        for h,v in dg.items():global_rating[h]+=v
        for k,v in dt.items():total[k]+=v
        for k,v in dvt.items():venue_total[k]+=v
        count.update(dc);venue_count.update(dvc)
    if set(out)!=set(targets):raise ValueError("Missing transfer targets")
    return out

def summarize(rows):
    if not rows:return None
    result={}
    for name in NAMES:
        pp=[{"race_id":r["race_id"],"baseline":r["metrics"]["baseline"],"candidate":r["metrics"][name]} for r in rows]
        m=[r["candidate"] for r in pp]
        rank_pair=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["baseline"]["ordered_logloss"]},"candidate":{"winner_logloss":r["candidate"]["ordered_logloss"]}} for r in pp]
        result[name]={"races":len(m),"winner_logloss":mean(x["winner_logloss"] for x in m),
          "winner_delta":mean(r["candidate"]["winner_logloss"]-r["baseline"]["winner_logloss"] for r in pp),
          "winner_delta_ci":paired_interval(pp),"winner_top1":sum(x["winner_top1"] for x in m),
          "ordered_logloss":mean(x["ordered_logloss"] for x in m),"ordered_delta_ci":paired_interval(rank_pair),
          "top5_overlap":mean(x["top5_overlap"] for x in m),"top5_exact":sum(x["top5_exact"] for x in m)}
    return {"races":len(rows),"days":len({r["race_id"][:10] for r in rows}),
      "coverage":{a:{"active_runner_rows":sum(len(r["support"][a]) for r in rows),
           "supported_runner_rows":sum(sum(n>0 for n in r["support"][a]) for r in rows),
           "support_5plus":sum(sum(n>=5 for n in r["support"][a]) for r in rows)} for a in AXES},
      "metrics":result}

def run():
    if (DEST/"summary.json").exists():return
    sa.DEST=DEST/"reconstruction"
    records,targets,contexts,vol=sa.load()
    large=set(sorted(vol,key=lambda v:(-vol[v],str(v)))[:10])
    snaps=snapshot(records,targets,contexts,large)
    print("Transfer rating snapshots",len(snaps),flush=True)
    q4.START=sa.START;q4.DEST=DEST/"reconstruction"
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    ce.NAMES=NAMES
    output=[]
    for row in rows:
        rid=row["race_id"];p=ce.predict(row,snaps[rid],objects,activation,bundle)
        output.append({"race_id":rid,"venue":contexts[rid]["venue"],"direction":contexts[rid]["direction"],
                       "support":p["support"],"metrics":ce.metrics(p,targets[rid])})
    discovery=[r for r in output if r["race_id"][:10]<sa.SPLIT]
    check=[r for r in output if r["race_id"][:10]>=sa.SPLIT]
    def groups(rs):
        return {"all":summarize(rs),
                "left":summarize([r for r in rs if r["direction"]=="CORDE_GAUCHE"]),
                "right":summarize([r for r in rs if r["direction"]=="CORDE_DROITE"]),
                "large":summarize([r for r in rs if r["venue"] in large]),
                "other":summarize([r for r in rs if r["venue"] not in large])}
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(output),"large_volume_venues":sorted(large),
         "discovery":groups(discovery),"check":groups(check),"model_modified":False,"promotion_allowed":False})
    dump(DEST/"rows.json",output)
    print("Track family transfer audit complete",len(discovery),len(check),flush=True)

if __name__=="__main__":run()
