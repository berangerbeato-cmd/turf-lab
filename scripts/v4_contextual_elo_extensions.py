"""Research-only metadata audit, maturity Elo and context interactions.
All outcomes used to update ratings strictly after each target day.
No edits to the active model or earlier experiments.
"""
import gc
import json
import math
import re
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

DEST=OUT/"contextual_elo_extensions"
REF="config/research_track_reference_seed.json"
ORIGINAL=q4.DEST
AXES=("maturity","distance_maturity","distance_direction","distance_departure","departure_extended","direction")
NAMES=("baseline",)+AXES+("combined",)
PROTOCOL={"version":"contextual_elo_extensions_1","axes":AXES,"candidates":NAMES,
          "age_bands":[4,7],"prior":5,"k":32,"scale":400,
          "source":"explicit archived course and detail metadata; no inference from absence of autostart",
          "track_reference":"audit only; no historical imputation without race-specific proof",
          "primary":"distance_maturity","research_only":True,"no_fit_no_tuning":True,
          "limitations":["Q4 1000 previously inspected; exploratory only.",
          "Age bands and interaction definitions fixed by investigator, not selected on results.",
          "Race-day track condition not inferred from track surface. External track reference currently partial.",
          "No independent validation or production change."]}

def age_band(p):
    age=p.get("age")
    if not isinstance(age,int) or isinstance(age,bool) or age<2 or age>20:return None
    return "YOUNG" if age<=4 else "MATURE" if age<=7 else "OLDER"

def departure(record):
    base=ce.contexts(record)["departure"]
    found=set()
    if base in ("AUTOSTART","VOLTE_EXPLICITE"):found.add(base)
    fields=("typeDepart","modeDepart","depart","startType","typeDeDepart","parcours","conditions")
    for block in (record.get("course"),record.get("detail")):
        if not isinstance(block,dict):continue
        for field in fields:
            v=ce.scalar(block.get(field))
            if not v:continue
            if re.search(r"\bAUTO[ -]?START\b",v):found.add("AUTOSTART")
            if re.search(r"\bVOLT[ÉE]\b",v):found.add("VOLTE_EXPLICITE")
    if len(found)>1:return None,"CONFLICT"
    if not found:return None,"MISSING"
    chosen=next(iter(found))
    return chosen,"ORIGINAL" if base==chosen else "ADDITIONAL_EXPLICIT"

def meta(record):
    ctx=ce.contexts(record);course=record.get("course") or {};detail=record.get("detail") or {}
    if not isinstance(detail,dict):detail={}
    dep,source=departure(record)
    extras={}
    for axis,fields in ce.PROTOCOL["source_fields"].items():
        a=ce.first(course,fields);b=ce.first(detail,fields)
        extras[axis]={"programme":a,"detail":b,"value":a or b if not (a and b and a!=b) else None,"conflict":bool(a and b and a!=b)}
    return {**ctx,"departure_extended":dep,"departure_source":source,"extras":extras}

def key_for(axis,p,c):
    age=age_band(p);d=c["distance"];dep=c["departure_extended"];direction=c["extras"]["direction"]["value"]
    parts={"maturity":[age],"distance_maturity":[d,age],"distance_direction":[d,direction],
           "distance_departure":[d,dep],"departure_extended":[dep],"direction":[direction]}[axis]
    return tuple(parts) if all(x is not None for x in parts) else None

def ratings(records,targets,metadata):
    g=defaultdict(float);local=defaultdict(float);count=Counter();out={}
    for day,group in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        dg=defaultdict(float);dl=defaultdict(float);dc=Counter()
        for race in group:
            rid=race["race_id"];c=metadata[rid]
            ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps]
            if len(set(ids))!=len(ids):raise ValueError("Duplicate horse")
            base=np.array([g[h] for h in ids],float)
            keys={a:[(h,a,k) if (k:=key_for(a,p,c)) is not None else None for h,p in zip(ids,ps)] for a in AXES}
            vals={a:np.array([local[k] if k is not None else 0. for k in ks]) for a,ks in keys.items()}
            sup={a:np.array([count[k] if k is not None else 0 for k in ks]) for a,ks in keys.items()}
            corrections={a:vals[a]*sup[a]/(sup[a]+5.) for a in AXES}
            if rid in targets:
                combined=np.mean([corrections[a] for a in AXES if a!="direction"],axis=0)
                allvals={"baseline":ce.center(base)/400.,
                         **{a:ce.center(base+corrections[a])/400. for a in AXES},
                         "combined":ce.center(base+combined)/400.}
                out[rid]={"numbers":nums,"identities":ids,"context":c,
                         "ratings":{n:v.tolist() for n,v in allvals.items()},
                         "support":{a:s.tolist() for a,s in sup.items()}}
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            norm=max(1,len(take)-1)
            upd=32.*(actual-ce.expected(base[take])).sum(axis=1)/norm
            for i,v in zip(take,upd):dg[ids[i]]+=float(v)
            for a,ks in keys.items():
                upd=32.*(actual-ce.expected((base+vals[a])[take])).sum(axis=1)/norm
                for i,v in zip(take,upd):
                    if ks[i] is not None:dl[ks[i]]+=float(v);dc[ks[i]]+=1
        for h,v in dg.items():g[h]+=v
        for k,v in dl.items():local[k]+=v
        count.update(dc)
    if set(out)!=set(targets):raise ValueError("Missing targets")
    return out

def audit(metadata,targets,records):
    registry=read(REF)["tracks"];by=defaultdict(list);counts=Counter();ages=Counter()
    for rid,c in metadata.items():
        by[c["venue"]].append(c)
    for r in records:
        if r["race_id"] in targets:
            for p in r["participants"]:
                if p.get("statut")=="PARTANT":ages[age_band(p) or "MISSING"]+=1
    selected=[metadata[r] for r in targets]
    for c in selected:counts[c["departure_source"]]+=1
    venue={}
    for name,cs in by.items():
        venue[name or "MISSING"]={"archive_races":len(cs),"observed_direction":dict(Counter(c["extras"]["direction"]["value"] or "MISSING" for c in cs)),
             "observed_surface":dict(Counter(c["extras"]["surface"]["value"] or "MISSING" for c in cs)),
             "reference":registry.get(name)}
    return {"reference_venues":len(registry),"archive_venues":len(by),"target_venues":len({c["venue"] for c in selected}),
        "target_races_with_reference":sum(c["venue"] in registry for c in selected),
        "target_races_with_explicit_reference_length":sum(registry.get(c["venue"],{}).get("length_m") is not None for c in selected),
        "departure_original":sum(c["departure"] is not None for c in selected),
        "departure_extended":sum(c["departure_extended"] is not None for c in selected),
        "departure_source":dict(counts),"age_bands_runner_rows":dict(ages),
        "metadata_coverage":{a:{"programme":sum(c["extras"][a]["programme"] is not None for c in selected),
                 "detail":sum(c["extras"][a]["detail"] is not None for c in selected),
                 "merged":sum(c["extras"][a]["value"] is not None for c in selected),
                 "conflicts":sum(c["extras"][a]["conflict"] for c in selected)} for a in ce.PROTOCOL["source_fields"]},
        "venues":venue,"reference_used_as_model_input":False}

def run():
    if (DEST/"summary.json").exists():return
    metadata={};original_compact=q4.compact
    def compact(record):
        metadata[record["race_id"]]=meta(record)
        return original_compact(record)
    q4.DEST=DEST/"reconstruction";q4.compact=compact
    try:records,targets=q4.load()
    finally:q4.compact=original_compact
    previous=read(ORIGINAL/"source_manifest.json");now=read(q4.DEST/"source_manifest.json")
    if previous["source_digest"]!=now["source_digest"] or set(previous["target_ids"])!=set(targets):raise ValueError("Q4 sources changed")
    report=audit(metadata,targets,records);dump(DEST/"track_metadata_audit.json",report)
    print("Metadata audit",report["departure_original"],report["departure_extended"],flush=True)
    snaps=ratings(records,targets,metadata)
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    # Process-local only: reuse the existing fixed predictor with new candidate names.
    ce.NAMES=NAMES
    scored=[]
    for row in rows:
        rid=row["race_id"];p=ce.predict(row,snaps[rid],objects,activation,bundle)
        scored.append({"race_id":rid,"metrics":ce.metrics(p,targets[rid]),"support":p["support"]})
    metrics=ce.summarize_rows(scored)
    base=read(ORIGINAL/"summary.json")["results"]["metrics"]["baseline"]
    if not math.isclose(metrics["baseline"]["winner_logloss"],base["winner_logloss"],abs_tol=1e-9):raise ValueError("Baseline mismatch")
    for name,m in metrics.items():
        m["top5_overlap_delta"]=m["top5_overlap"]-metrics["baseline"]["top5_overlap"]
        m["position_loss_delta"]=[a-b for a,b in zip(m["position_conditional_losses"],metrics["baseline"]["position_conditional_losses"])]
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"metrics":metrics,
         "supported_runner_rows":{a:sum(sum(n>0 for n in r["support"][a]) for r in scored) for a in AXES},
         "model_modified":False,"promotion_allowed":False})
    dump(DEST/"rows.json",scored)
    print("Context extension research complete",len(scored),flush=True)

if __name__=="__main__":run()
