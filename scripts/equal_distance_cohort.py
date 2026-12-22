"""First 200 common prospective races from immutable equal-distance daily forecasts."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib,json,subprocess
from scripts.daily_preparation_plan import distance_exclusion
from scripts.score_history_repair_prospective import verified_top5,History

START="2026-12-22"
RELEASE="50849480651"
TARGET=200
ROOT=Path("reports/equal_distance_cohort")
MODELS=("V3","V4","Full50","LightGBM","CatBoost","Fusion")
KEYS=("4O","4D","5O","5D")
COLORS=("red","orange","yellow","green")
def read(p):return json.loads(Path(p).read_text())
def stamp(s):return datetime.fromisoformat(s.replace("Z","+00:00"))
def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def archived(p):
    history=subprocess.check_output(["git","log","--format=%cI","--",str(p)],text=True).splitlines()
    if len(history)!=1:raise ValueError("Missing or modified daily archive")
    return stamp(history[0])

def selections(s,active):
    grid=s["dashboard"]
    score=grid["confidence"]
    if type(score)!=int or not 0<=score<=100:raise ValueError("Confidence")
    picks={}
    for key in KEYS:
        k=int(key[0])
        ranks=grid["component_ranks"][key]
        all_picks={m:s["paired"][m][:k] if m in ("V3","V4") else ranks[m] for m in MODELS}
        if grid[key]["numbers"]!=(ranks[grid[key]["model"]] if key.endswith("O") else sorted(ranks["Fusion"])):
            raise ValueError("Dashboard mismatch")
        all_picks["Dashboard"]=grid[key]["numbers"]
        for seq in all_picks.values():
            if len(seq)!=k or len(set(seq))!=k or not set(seq)<=active:raise ValueError("Invalid selection")
        picks[key]=all_picks
    return score,picks

def measure(picks,truth):
    result={}
    for m in (*MODELS,"Dashboard"):
        stats={}
        for key in KEYS:
            seq=picks[key][m]
            actual=truth[:int(key[0])]
            stats[key]=int(seq==actual if key.endswith("O") else set(seq)==set(actual))
        stats["overlap5"]=len(set(picks["5D"][m])&set(truth))
        result[m]=stats
    return result

def aggregate(rows):
    n=len(rows)
    out={"n":n,"models":{}}
    if not n:return out
    for m in (*MODELS,"Dashboard"):
        v=[r["performance"][m] for r in rows]
        out["models"][m]=dict(hits={k:sum(a[k] for a in v) for k in KEYS},
                              mean_overlap5=sum(a["overlap5"] for a in v)/n)
    return out

def validate(path,s,lock):
    rid=s["race_id"]
    start=stamp(s["scheduled_start"])
    commit=archived(path)
    if (path.parent.name!=s["request_id"] or rid!=path.parents[2].name+"_"+path.parents[1].name or
        s["release"]!=RELEASE or s["model_hashes"]!=lock or
        s["status"]!="PRESTART_RESEARCH_OUTSIDE_COHORT" or
        not stamp(s["generated_at"]).replace(microsecond=0)<=commit<start):
        raise ValueError("Wrong scope or late archive")
    base=Path(s["source"]).parent
    if set(s["source_hashes"])!={"prediction.json","history_repair_shadow_v1_1.json","v4_speed_context.json","v4_aux_context.json","v4_integrated.json"}:
        raise ValueError("Source set")
    if any(digest(base/f)!=d for f,d in s["source_hashes"].items()):raise ValueError("Changed inputs")
    pred=read(base/"prediction.json")
    t=pred["target_snapshot"]
    if (pred["race_id"]!=rid or pred["history_sha256"]!=s["history_sha256"] or stamp(pred["scheduled_start"])!=start
        or not stamp(pred["predicted_at"])<=stamp(s["generated_at"])<start
        or distance_exclusion(t["course"],t["participants"])):
        raise ValueError("Ineligible input")
    active={p["numPmu"] for p in t["participants"] if p["statut"]=="PARTANT"}
    score,picks=selections(s,active)
    return commit,pred,score,picks

def main():
    report=ROOT/"summary.json"
    if report.exists() and read(report)["complete"]:return
    lock=read("models/equal_"+RELEASE+"/complete.json")["hashes"]
    hist=History();cache={};eligible={};excluded=[];waiting=[];rows=[]
    for path in sorted(Path("reports/daily_full50").glob("*/*/batch-*/status.json")):
        if path.parents[2].name<START:continue
        try:
            s=read(path)
            commit,pred,score,picks=validate(path,s,lock)
            rid=s["race_id"]
            candidate=(commit,str(path),pred,score,picks)
            if rid not in eligible or candidate[:2]<eligible[rid][:2]:eligible[rid]=candidate
        except (ValueError,KeyError,TypeError,OSError) as exc:
            excluded.append(dict(path=str(path),reason=str(exc)))
    for rid,(commit,source,pred,score,picks) in eligible.items():
        day=rid[:10]
        if day not in cache:cache[day]=hist.day(day)
        truth,reason=verified_top5(cache[day],pred,commit.isoformat())
        if truth is None:
            dest=waiting if reason=="AWAITING_VERIFIED_RESULT" else excluded
            dest.append(dict(race_id=rid,reason=reason))
            continue
        record=next(r for r in cache[day]["records"] if r["race_id"]==rid)
        if distance_exclusion(record.get("course",{}),record["participants"]):
            excluded.append(dict(race_id=rid,reason="Official distances not uniform or unavailable"))
            continue
        color=COLORS[sum(score>=v for v in (50,70,80))]
        rows.append(dict(race_id=rid,start=pred["scheduled_start"],source=source,confidence=score,
                         color=color,truth=truth,performance=measure(picks,truth)))
    rows.sort(key=lambda r:(stamp(r["start"]),r["race_id"]))
    rows=rows[:TARGET]
    summary=dict(start=START,target=TARGET,release=RELEASE,checked_at=datetime.now(timezone.utc).isoformat(),
        protocol="Earliest valid prestart archive per race. First 200 verified in start order. O exact order, D exact set. 5D overlap out of five.",
        thresholds=dict(red=0,orange=50,yellow=70,green=80),
        captured=len(eligible),verified=len(rows),pending=waiting,excluded=excluded,complete=len(rows)==TARGET,
        overall=aggregate(rows),by_color={c:aggregate([r for r in rows if r["color"]==c]) for c in COLORS},
        checkpoints={str(n):aggregate(rows[:n]) for n in (50,100,200) if len(rows)>=n},scored=rows)
    ROOT.mkdir(exist_ok=True,parents=True)
    report.write_text(json.dumps(summary,indent=2,ensure_ascii=False)+"\n")
    print("Cohort",len(eligible),len(rows),len(waiting),len(excluded))
    if eligible=={} and excluded:raise ValueError(excluded[:3])

if __name__=="__main__":main()
