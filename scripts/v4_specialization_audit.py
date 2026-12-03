"""Research-only specialization audit: distinguish track volumes from performance.
2026 H1 selects descriptive groups; H2 Q3 checks the frozen selection.
Both periods have already been used in prior research, not independent validation.
"""
import gc
import math
from collections import Counter,defaultdict
from itertools import groupby
from statistics import mean
from pathlib import Path
import numpy as np
from turf_lab.history_sync import History,read_gzip
from turf_lab.month_history import identity
from turf_lab.pilot import active
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read
from scripts.analyze_v4_opposition import paired_interval
import scripts.v4_q4_historical_control as q4
import scripts.v4_contextual_elo as ce

DEST=OUT/"specialization"
START="2026-01-01"
SPLIT="2026-07-01"
END="2026-09-30"
NAMES=("baseline","direction")
PROTOCOL={"version":"specialization_audit_1","discovery":[START,"2026-06-30"],"check":[SPLIT,END],
 "volume_definition":"historical 2022-2025 count; top ten versus remaining venues; previously unseen separate",
 "selected_venues":"up to five highest mean winner gain over uniform on discovery with >=80 races; lock before check aggregation",
 "primary":"winner logloss relative to uniform log(field size); compare paired baseline vs direction",
 "ranking":"top5 overlap and exact, plus ordered loss relative to uniform without replacement",
 "direction_switch":"last explicitly known prior start direction; no same-day outcomes or arbitrary fill; descriptive only",
 "no_fit":True,"no_automatic_promotion":True,"research_only":True,
 "limitations":["Historical 2026 dates were previously used in broad studies; no virgin holdout.",
 "Final declarations and reconstructed history may differ from original prestart captures.",
 "Relative-to-uniform skill adjusts for field size but not all differences in race composition.",
 "Venue selection is exploratory, not a change to prospective cohort or production scope.",
 "No odds, stakes or profitability inference."]}

def load():
    hist=History();policy=read("config/full_history_protocol.json")
    records=[];targets={};contexts={};vol=Counter();excluded=Counter()
    for rid,entry in sorted(hist.entries.items()):
        day=rid[:10]
        if day>END or day[:7] in policy["excluded_months"] or rid in policy["excluded_races"]:continue
        r=read_gzip(entry["file"],entry["sha256"])
        if r["date"]!=day or r["race_id"]!=rid:raise ValueError("Source identity mismatch")
        if sum(p.get("ordreArrivee")==1 for p in r["participants"])!=1:
            if day>=START:excluded["nonunique_winner"]+=1
            continue
        ctx=ce.contexts(r);contexts[rid]=ctx
        row=q4.compact(r);records.append(row)
        if day<START:vol[ctx["venue"]]+=1;continue
        t=q4.truth(row)
        if t is None or sum(p.get("statut")=="PARTANT" for p in r["participants"])<6:
            excluded["not_unique_top5_or_small_field"]+=1;continue
        targets[rid]=t
    if not targets:raise ValueError("No targets")
    dump(DEST/"source_manifest.json",{"protocol":PROTOCOL,"targets":sorted(targets),"history_records":len(records),
         "historical_venue_counts":dict(vol),"excluded":dict(excluded)})
    return records,targets,contexts,vol

def switches(records,targets,contexts):
    last={};out={}
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        updates=defaultdict(set)
        for r in iterator:
            rid=r["race_id"];d=contexts[rid]["direction"]
            ps=[p for p in r["participants"] if p.get("statut")=="PARTANT"]
            if rid in targets:
                out[rid]={p["numPmu"]:("UNKNOWN" if d is None or identity(p) not in last else
                        "SAME" if last[identity(p)]==d else "SWITCH") for p in ps}
            if d in ("CORDE_GAUCHE","CORDE_DROITE"):
                for p in ps:updates[identity(p)].add(d)
        for h,ds in updates.items():
            if len(ds)==1:last[h]=next(iter(ds))
            else:last.pop(h,None)
    return out

def summary(rows):
    if not rows:return None
    result={"races":len(rows),"days":len({r["race_id"][:10] for r in rows}),
            "mean_field":mean(r["n"] for r in rows)}
    for name in NAMES:
        a=[r["metrics"][name] for r in rows]
        result[name]={"winner_logloss":mean(m["winner_logloss"] for m in a),
          "winner_skill_vs_uniform":mean(math.log(r["n"])-m["winner_logloss"] for r,m in zip(rows,a)),
          "top1":mean(m["winner_top1"] for m in a),
          "top5_overlap":mean(m["top5_overlap"] for m in a),
          "top5_exact":sum(m["top5_exact"] for m in a),
          "ordered_skill_vs_uniform":mean(sum(math.log(r["n"]-i) for i in range(5))-m["ordered_logloss"] for r,m in zip(rows,a))}
    pair=[{"race_id":r["race_id"],"baseline":r["metrics"]["baseline"],"candidate":r["metrics"]["direction"]} for r in rows]
    result["direction_delta"]=mean(r["candidate"]["winner_logloss"]-r["baseline"]["winner_logloss"] for r in pair)
    result["direction_delta_ci"]=paired_interval(pair)
    return result

def run():
    if (DEST/"summary.json").exists():return
    records,targets,contexts,vol=load()
    top10=set(sorted(vol,key=lambda n:(-vol[n],str(n)))[:10])
    switch=switches(records,targets,contexts)
    snaps=ce.residual_snapshot(records,targets,contexts)
    q4.START=START;q4.DEST=DEST/"reconstruction"
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    ce.NAMES=NAMES
    output=[]
    for row in rows:
        rid=row["race_id"];p=ce.predict(row,snaps[rid],objects,activation,bundle)
        c=contexts[rid];truth=targets[rid];nums=p["numbers"]
        by=switch[rid];winner=truth[0]
        horse=[]
        for i,n in enumerate(nums):
            horse.append({"state":by[n],"won":int(n==winner),"top5":int(n in truth),
                          "p":p["predictions"]["baseline"]["p"][i]})
        output.append({"race_id":rid,"venue":c["venue"],"direction":c["direction"],"departure":c["departure"],
                     "distance":c["distance"],"n":len(nums),"horse_switch":horse,"metrics":ce.metrics(p,truth)})
    discovery=[r for r in output if r["race_id"][:10]<SPLIT]
    check=[r for r in output if r["race_id"][:10]>=SPLIT]
    if not discovery or not check:raise ValueError("Empty split")
    def grouped(rs,key):
        groups=defaultdict(list)
        for r in rs:groups[key(r)].append(r)
        return groups
    dv=grouped(discovery,lambda r:r["venue"])
    qualified={k:mean(math.log(r["n"])-r["metrics"]["baseline"]["winner_logloss"] for r in v) for k,v in dv.items() if len(v)>=80 and k is not None}
    chosen=sorted(qualified,key=lambda k:(-qualified[k],k))[:5]
    dump(DEST/"selection_lock.json",{"protocol":PROTOCOL,"top10_volume":sorted(top10),"selected_discovery_venues":chosen,
         "selection_skill":qualified,"discovery_races":len(discovery)})
    def reports(rs):
        groups={"all":rs,"Vincennes":[r for r in rs if r["venue"]=="VINCENNES"],
            "top10_volume":[r for r in rs if r["venue"] in top10],
            "other_known_venues":[r for r in rs if r["venue"] in vol and r["venue"] not in top10],
            "unseen_venues":[r for r in rs if r["venue"] not in vol],
            "selected_discovery":[r for r in rs if r["venue"] in chosen],
            "outside_selection":[r for r in rs if r["venue"] not in chosen]}
        for k,v in grouped(rs,lambda r:r["direction"] or "UNKNOWN").items():groups["direction:"+k]=v
        for k,v in grouped(rs,lambda r:(r["direction"] or "UNKNOWN")+"|"+(r["distance"] or "UNKNOWN")).items():
            if len(v)>=30:groups["direction_distance:"+k]=v
        horse_groups=defaultdict(list)
        for r in rs:
            for h in r["horse_switch"]:horse_groups[h["state"]].append(h)
        return {"groups":{k:summary(v) for k,v in groups.items()},
                "venues":{k:summary(v) for k,v in grouped(rs,lambda r:r["venue"]).items() if len(v)>=30},
                "horse_switch":{k:{"rows":len(v),"win_rate":mean(h["won"] for h in v),
                            "top5_rate":mean(h["top5"] for h in v),"predicted_win_rate":mean(h["p"] for h in v)}
                     for k,v in horse_groups.items()}}
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(output),"discovery":reports(discovery),"check":reports(check),
         "top10_volume":sorted(top10),"selected_discovery_venues":chosen,"model_modified":False,"promotion_allowed":False})
    print("Specialization audit complete",len(discovery),len(check),flush=True)

if __name__=="__main__":run()
