"""Daily three-model research batch. Separate from the prospective cohort."""
import argparse, math, os
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
from scripts.full50_prospective import (FILES,now,stamp,read,sha,history_for,
    scalar,full_prob,identity,active,enhanced_frame,dump)
from scripts.score_v4_integrated_prospective import assert_reproduced
from turf_lab.v4_multifeature_inference import run as reproduce_v4
from scripts.train_v4_full import matrix_for
from scripts.operational_topk import weights,best_set,set_probability
from scripts.daily_excel import ordered_top5

from scripts.daily_release import release, calculate, RELEASE, ROOT

def rank_summary(row,model,top5=None):
    nums=[h["number"] for h in active(row)]
    raw=np.asarray(model["coefficients"])@matrix_for(row,np.asarray(model["mean"]),np.asarray(model["scale"])).T
    stage=(raw/np.asarray(model["temperatures"])[:,None]).tolist()
    w=weights(stage)
    results={}
    for k in (3,4,5):
        if k==5 and top5 is not None:
            ix=[nums.index(n) for n in top5];mass=set_probability(w,ix)
        else:
            ix,mass=best_set(w,k)
        results["top"+str(k)]={"numbers":sorted(nums[i] for i in ix),"joint_probability":mass}
    order,mass=ordered_top5(nums,stage)
    results["Top 5 ordre"]={"numbers":list(order),"joint_probability":mass}
    return results

def compute(src,stats):
    pred=read(src.parent/FILES[0])
    target=pred["target_snapshot"]
    extras={str(p["numPmu"]):scalar(p,target,stats) for p in target["participants"]}
    models,old,new,coverage=calculate(src,extras)
    fitted=release()
    joint={"V4":rank_summary(old,fitted["v4"]["ranking"]),
           "FULL50":rank_summary(new,fitted["full50"]["ranking"])}
    from scripts.daily_dashboard import dashboard
    from scripts.train_v4_full import rank_top5
    third=dict(target,runners=pred["models"]["available_history_v3"]["runners"])
    paired={"V3":rank_top5(third,fitted["v3"]["ranking"]),
            "V4":rank_top5(old,fitted["v4"]["ranking"])}
    return dict(paired=paired,release=RELEASE,model_hashes=read(ROOT/"complete.json")["hashes"],
                coverage=coverage,extras=extras,models=models,dashboard=dashboard(new),topk=joint)

def run():
    req=read("config/prediction_request.json");st=read("reports/operational/request_status.json")
    rid=req["date"]+"_R"+str(req["reunion"])+"C"+str(req["course"])
    if st["request_id"]!=req["request_id"] or st["race_id"]!=rid or st["status"]!="SUCCESS":raise ValueError("Missing new V3/V4 request")
    src=Path(st["v4_report"]);saved=read(src);pred=read(src.parent/FILES[0])
    repair,speed,aux=[read(src.parent/f) for f in FILES[1:4]]
    start=stamp(pred["scheduled_start"]);gen=stamp(saved["generated_at"])
    if (pred["race_id"]!=rid or saved["race_id"]!=rid or repair["race_id"]!=rid
        or repair["source_request_id"]!=req["request_id"] or repair["is_independent_prospective_validation"] is not False
        or pred["recommendations_allowed"] is not False or saved["recommendations_allowed"] is not False
        or saved["evidence"]["quotes"] is not None or not stamp(pred["predicted_at"])<=gen<now()<start):
        raise ValueError("Wrong or late baseline evidence")
    verified=reproduce_v4(*(src.parent/f for f in FILES[:4]),now=gen)
    for k in ("gagnant","winner_ranking","top5","model_sha256","research_improvements"):
        assert_reproduced(saved[k],verified[k],k)
    today=now().astimezone(ZoneInfo("Europe/Paris")).date()
    if today.isoformat()!=req["date"]:raise ValueError("Not today's request")
    hashes,stats=history_for(today)
    if pred["history_sha256"] not in hashes:raise ValueError("History parity failure")
    values=compute(src,stats)
    finished=now()
    if finished>=start:raise ValueError("Late completion")
    dest=Path("reports/daily_full50")/req["date"]/rid.split("_")[1]/req["request_id"]/"status.json"
    if dest.exists():raise ValueError("Refusing to overwrite")
    dump(dest,{"race_id":rid,"request_id":req["request_id"],"status":"PRESTART_RESEARCH_OUTSIDE_COHORT",
        "generated_at":finished.isoformat(),"scheduled_start":start.isoformat(),"source":str(src),
        "source_hashes":{f:sha(src.parent/f) for f in FILES},"history_sha256":pred["history_sha256"],**values,"recommendations_allowed":False})
    print(dest,flush=True)

def selftest():
    from scripts.full50_prospective import selftest as check
    check();m=release()["full50"]
    # Synthetic runner frame: tests actual frozen inference and ranking, never live data.
    row={"venue":"TEST","start_type":"AUTOSTART","distance_m":2100,
         "runners":[{"number":i+1,"non_runner":False,"features":[0.]*50} for i in range(6)]}
    p=full_prob(row,m)
    assert len(p)==6 and abs(sum(p.values())-1)<1e-9
    x=rank_summary(row,m["ranking"])
    assert set(x)=={"top3","top4","top5","Top 5 ordre"}
    assert abs(x["top5"]["joint_probability"]-1/6)<1e-8
    print("Frozen daily Full50 synthetic inference OK")

if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--self-test",action="store_true")
    if a.parse_args().self_test:selftest()
    else:run()
