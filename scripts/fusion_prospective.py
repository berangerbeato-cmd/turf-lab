"""Independent forward test. One shared 2025 confidence score, no backfilling."""
from pathlib import Path
from datetime import timedelta
import itertools
from functools import lru_cache
from scipy.special import softmax
from zoneinfo import ZoneInfo
import numpy as np
import lightgbm as lgb
from catboost import CatBoostRanker,CatBoostClassifier
from scripts.train_v4_full import matrix_for,rank_top5
from scripts.train_stage_ranking_v2 import features
from scripts.full50_prospective import (active,now,stamp,read,sha,dump,SOURCE,FILES,
    history_for,archived_at,confirm,enhanced_frame,identity,scalar,History,verified_top5)
ROOT=Path("reports/fusion_prospective")
BUNDLE=Path("models/fusion_forward_20261220")
START,END="2026-12-21","2027-03-22"
KEYS=["4O","4D","5O","5D"]
NAMES=["Full50","LightGBM","CatBoost","Fusion"]
TARGET=200

@lru_cache(None)
def links(n,t):
    # For every t-set, enumerate its possible last entrants and previous sets.
    prev={s:i for i,s in enumerate(itertools.combinations(range(n),t-1))}
    sets=list(itertools.combinations(range(n),t))
    parent=np.array([[prev[s[:i]+s[i+1:]] for i in range(t)] for s in sets])
    return np.array(sets),parent,np.array(list(prev),dtype=int)

def step(p,n,t):
    last,par,prev=links(n,t)
    den=1.-p[:,prev].sum(axis=2)
    assert np.min(den)>0
    return p[:,last]/den[:,par],par,last

def best(p,k,ordered):
    n=p.shape[2]
    a=np.ones((len(p),1))
    path=[]
    for j in range(k):
        edge,par,last=step(p[:,j],n,j+1)
        values=a[:,par]*edge
        if ordered:
            path.append((values.argmax(axis=2),par,last))
            a=values.max(axis=2)
        else:
            a=values.sum(axis=2)
    if not ordered:
        assert np.allclose(a.sum(axis=1),1)
    idx=a.argmax(axis=1)
    if not ordered:
        return last[idx]
    b=np.arange(len(p))
    result=[]
    for choice,par,last in reversed(path):
        c=choice[b,idx]
        result.append(last[idx,c])
        idx=par[idx,c]
    return np.asarray(result[::-1]).T

def base_order(r,base):
    x=matrix_for(r,np.asarray(base['mean']),np.asarray(base['scale']))
    z=np.asarray(base['coefficients'])@x.T
    result=[]
    for j in range(len(x)):
        result.append(max((h for h in range(len(x)) if h not in result),key=lambda h:z[min(j,4),h]))
    return np.array(result)

def predict(data,models,base):
    x,g,_,races=data
    original=[base_order(r,base) for r in races]
    design=[1./g]
    out={}
    for key,(cat,light) in models.items():
        k=int(key[0])
        c=cat.predict(x,thread_count=2) if key.endswith('O') else cat.predict(x,prediction_type='RawFormulaVal',thread_count=2)
        l=light.predict(x,raw_score=True,num_threads=2)
        assert np.isfinite(c).all() and np.isfinite(l).all()
        features=[];preds=[]
        for full,u,v in zip(original,np.split(l,g.cumsum()[:-1]),np.split(c,g.cumsum()[:-1]),strict=True):
            ranks=np.stack([full,np.argsort(-u,kind='stable'),np.argsort(-v,kind='stable')])
            # Equal-weight reciprocal rank fusion. No finish data used.
            score=(1./(3.+np.argsort(ranks,axis=1))).mean(axis=0)
            seq=np.argsort(-score,kind='stable')
            preds.append(np.vstack([ranks[:,:k],seq[:k]]))
            agree=np.mean([len(set(a[:k])&set(seq[:k]))/k for a in ranks])
            margin=score[seq[k-1]]-(score[seq[k]] if len(seq)>k else 0.)
            features.append([agree,margin,np.mean(ranks[:,:k]==seq[:k]),np.std(u),np.std(v)])
        out[key]=np.asarray(preds)
        design.extend(np.asarray(features).T)
    return out,np.stack(design,axis=1)


def bundle(BUNDLE=BUNDLE):
    lock=read(BUNDLE/'frozen.json')
    for file,h in lock['hashes'].items():
        if sha(BUNDLE/file)!=h: raise ValueError('changed model '+file)
    models={}
    for key in KEYS:
        cat=CatBoostRanker() if key.endswith('O') else CatBoostClassifier()
        cat.load_model(str(BUNDLE/(key+'.cbm')))
        models[key]=(cat,lgb.Booster(model_file=str(BUNDLE/(key+'.txt'))))
    return models,read(BUNDLE/'ranking.json'),lock['confidence'],sha(BUNDLE/'frozen.json')

def infer(row,models,base,conf):
    nums=[h['number'] for h in active(row)]
    x=features(row)
    assert x.shape==(len(nums),50) and len(set(nums))==len(nums)>=5
    p,z=predict((x,np.array([len(nums)]),None,[row]),models,base)
    score=float(((z[0]-conf['mean'])/conf['sd'])@conf['weights']+conf['intercept'])
    assert np.isfinite(score)
    ranks={key:{m:[nums[j] for j in seq] for m,seq in zip(NAMES,p[key][0])} for key in KEYS}
    assert ranks['5O']['Full50']==rank_top5(row,base)
    mat=matrix_for(row,np.asarray(base['mean']),np.asarray(base['scale']))
    z=np.asarray(base['coefficients'])@mat.T
    ranks['4O']['Full50_search']=[nums[i] for i in best(softmax(z[None,:4,:],axis=2),4,True)[0]]
    return dict(ranks=ranks,confidence=score,selected={k:score>=v for k,v in conf['cutoffs'].items()})

def path_for(rid):return ROOT/"forecasts"/rid[:10]/(rid.split("_")[1]+".json")
def capture(models,base,conf,lock):
    day=now().astimezone(ZoneInfo("Europe/Paris")).date();date=day.isoformat()
    if not START<=date<=END:return
    plan=SOURCE/date/"selection_plan.json"
    if not plan.exists():return
    planobj=read(plan)
    if planobj["selection_rule"]!="SCHEDULED_FIRST_TEN_FRENCH_HARNESS_WITH_40MIN_LEAD_V2" or len(planobj["selected"])>10:raise ValueError("unexpected daily plan")
    approved={a["race_id"] for a in planobj["selected"]}
    paths=[];skips=[];created=[]
    for src in sorted((SOURCE/date).glob("*/v4_integrated.json")):
        try:
            v=read(src);rid=v["race_id"]
            if rid not in approved or path_for(rid).exists():continue
            end=stamp(read(src.parent/"prediction.json")["scheduled_start"])
            if now()+timedelta(minutes=5)>=end:raise ValueError("insufficient prestart margin")
            if max(archived_at(src.parent/f) for f in FILES)>=end:raise ValueError("late baseline archive")
            paths.append(src)
        except (ValueError,OSError,KeyError,TypeError) as e:skips.append({"source":str(src),"reason":str(e)})
    if paths:
        hashes,stats=history_for(day)
        for src in paths:
            try:
                saved,pred,p4,p3=confirm(src);rid=pred["race_id"];end=stamp(pred["scheduled_start"])
                if pred["history_sha256"] not in hashes:raise ValueError("history has changed; no retrospective substitution")
                if not stamp(saved["generated_at"])<=archived_at(src)<now()<end:raise ValueError("late capture")
                t=pred["target_snapshot"];by={p["numPmu"]:p for p in t["participants"]}
                rr,_,_,_,_=enhanced_frame(pred,read(src.parent/FILES[1]),read(src.parent/FILES[2]),read(src.parent/FILES[3]),src.parent/FILES[0],stamp(saved["generated_at"]))
                old={**t,"runners":rr};new=dict(old,runners=[])
                for h in rr:
                    p=by[h["number"]]
                    if identity(p)!=h["horse_id"] or len(h["features"])!=47:raise ValueError("runner mismatch")
                    vals=scalar(p,t,stats)
                    new["runners"].append(dict(h,features=list(h["features"])+vals))
                result=infer(new,models,base,conf)
                finished=now()
                if finished+timedelta(minutes=1)>=end:raise ValueError("late completion")
                dest=path_for(rid)
                if dest.exists():raise ValueError("immutable capture")
                dump(dest,dict(race_id=rid,generated_at=finished.isoformat(),scheduled_start=pred['scheduled_start'],
                    source=str(src),source_hashes={x:sha(src.parent/x) for x in FILES},model_lock=lock,
                    history_sha256=pred['history_sha256'],research_only=True,recommendations_allowed=False,**result))
                created.append(rid)
            except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:
                skips.append(dict(source=str(src),reason=str(e)))
    dump(ROOT/'capture_status'/(date+'.json'),dict(checked_at=now().isoformat(),created=created,skips=skips))
    print("New prestart records",len(created),"skipped",len(skips))

def names(k):
    return NAMES+(['Full50_search'] if k=='4O' else [])

def hits(f,truth):
    out={}
    for key in KEYS:
        k=int(key[0])
        out[key]={}
        for m in names(key):
            seq=f['ranks'][key][m]
            assert len(seq)==len(set(seq))==k
            out[key][m]=int(seq==truth[:k] if key.endswith('O') else set(seq)==set(truth[:k]))
    return out

def aggregate(rows):
    return dict(n=len(rows),hits={k:{m:sum(r['hits'][k][m] for r in rows) for m in names(k)} for k in KEYS})

def score(conf,lock):
    hist=History();cache={};valid=[];pending=[];invalid=[]
    paths=sorted(ROOT.glob("forecasts/*/*.json"))
    for dest in paths:
        try:
            f=read(dest);rid=f["race_id"];src=Path(f["source"]);pred=read(src.parent/"prediction.json")
            if not (START<=rid[:10]<=END and dest==path_for(rid) and rid==pred['race_id']
                    and f['scheduled_start']==pred['scheduled_start'] and f['model_lock']==lock
                    and f["source_hashes"]=={x:sha(src.parent/x) for x in FILES}
                    and f["history_sha256"]==pred["history_sha256"]
                    and f["selected"]=={k:f["confidence"]>=v for k,v in conf["cutoffs"].items()}):
                raise ValueError("changed evidence")
            try:committed=archived_at(dest)
            except ValueError as e:
                if str(e)=="not yet archived":pending.append(dict(race_id=rid,reason="awaiting archive"));continue
                raise
            if not stamp(f["generated_at"])<=committed<stamp(f["scheduled_start"]):raise ValueError("late archive")
            day=rid[:10]
            if day not in cache:cache[day]=hist.day(day)
            truth,status=verified_top5(cache[day],pred,committed.isoformat())
            if truth is None:
                pending.append(dict(race_id=rid,reason=status));continue
            valid.append(dict(race_id=rid,start=f['scheduled_start'],selected=f['selected'],hits=hits(f,truth)))
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as e:
            invalid.append(dict(source=str(dest),reason=str(e)))
    valid.sort(key=lambda r:(stamp(r['start']),r['race_id']))
    rows=valid[:TARGET]
    summary=dict(checked_at=now().isoformat(),start=START,end=END,target=TARGET,model_lock=lock,
        research_only=True,primary="5D Fusion versus Full50, all paired races",
        definitions="O exact sequence, D exact set including correct sequence. Threshold labels refer to 2025 coverage.",
        thresholds=conf['cutoffs'],captured=len(paths),verified=len(rows),overall=aggregate(rows),
        filtered={k:aggregate([r for r in rows if r['selected'][k]]) for k in conf['cutoffs']},
        pending=pending,invalid=invalid,scored=rows,validation_ready=len(rows)==TARGET)
    dump(ROOT/'summary.json',summary)
    print("Fusion verified",len(rows),"pending",len(pending),"invalid",len(invalid))

def main():
    models,base,conf,lock=bundle()
    mock=dict(runners=[dict(number=i+1,non_runner=False,features=[float(i%3)/10]*50) for i in range(9)])
    result=infer(mock,models,base,conf)
    seq=result['ranks']['5O']['Full50']
    assert hits(result,seq)['5O']['Full50']==1 and hits(result,seq[::-1])['5O']['Full50']==0
    assert hits(result,seq[::-1])['5D']['Full50']==1
    print('Fusion forward self-test OK',lock)
    previous=ROOT/'summary.json'
    if previous.exists() and read(previous)['validation_ready']:return
    capture(models,base,conf,lock)
    score(conf,lock)

if __name__=='__main__':main()
