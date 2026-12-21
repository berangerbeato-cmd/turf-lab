"""Train candidate models only. No replacement of deployed weights or historical forecasts."""
import json, pickle, sys
from pathlib import Path
import numpy as np
from scipy.optimize import minimize, minimize_scalar
from scipy.special import expit, softmax, logit
import lightgbm as lgb
from catboost import CatBoostRanker, CatBoostClassifier, Pool
from scripts.train_v4_full import fit_ranker, add_truth, rank_top5, read, save, sha, matrix_for
from scripts.full50_prospective import full_prob
from scripts import fusion_prospective as fusion
from scripts.train_stage_ranking_v2 import features
from turf_lab.fast_logit import fit
from turf_lab.pilot import active, probabilities, vector
from turf_lab.available_history_research import calibrate_temperature
from turf_lab.v4_next_research import fit_context_temperatures, apply_context
from turf_lab.stage_ranking import strengths, ordered, unordered

OUT = Path("equal_distance")
POLICY = read("config/v4_multifeature_training.json")
DATES = ["2026-01-01","2026-04-01","2026-07-01"]

def split(rows):
    parts = [[] for _ in range(4)]
    for r in rows:
        parts[sum(r["date"] >= day for day in DATES)].append(r)
    assert all(parts)
    print("Train, tune, confidence, retrospective test:", list(map(len,parts)))
    return parts

def logistic(x, y, ridge=.003):
    x = np.column_stack((np.ones(len(x)), x))
    y = np.asarray(y)
    def loss(w):
        z = x @ w
        reg = ridge*w
        reg[0] = 0.
        return (np.mean(np.logaddexp(0.,z)-y*z)+.5*w@reg,
                x.T@(expit(z)-y)/len(y)+reg)
    res = minimize(loss,np.zeros(x.shape[1]),jac=True,method="L-BFGS-B")
    assert res.success and np.isfinite(res.x).all()
    return res.x

def context_fit(train,tune,model,temp,dq):
    transform = model["transform"]
    pairs = [(vector(h["features"],transform),dq[r["race_id"]][h["number"]])
             for r in train for h in active(r) if dq[r["race_id"]][h["number"]] is not None]
    x,y = zip(*pairs)
    assert 0 < np.mean(y) < 1
    w = logistic(np.asarray(x),y)
    def scaled(row):
        p = probabilities(row,model)
        a = {n:v**(1/temp) for n,v in p.items()}
        return {n:v/sum(a.values()) for n,v in a.items()}
    predictions = [scaled(r) for r in tune]
    ctx = fit_context_temperatures(tune,predictions)
    samples = []
    for r,p in zip(tune,predictions):
        p,_ = apply_context(p,r["venue"],r["start_type"],r["distance_m"],ctx)
        hs = active(r)
        z = w[0]+np.asarray([vector(h["features"],transform) for h in hs])@w[1:]
        samples.append((np.log([max(1e-14,p[h["number"]]) for h in hs]),
                        -np.logaddexp(0.,z),next(i for i,h in enumerate(hs) if h["won"])))
    def loss(a):
        return np.mean([np.logaddexp.reduce(l+a*s)-l[i]-a*s[i] for l,s,i in samples])
    opt = minimize_scalar(loss,method="bounded",bounds=(-1.,1.))
    assert opt.success
    return dict(transform=transform,weights=w.tolist()),dict(context=ctx,dq_tilt=float(opt.x))

def sport(rows,width,truth,dq,name):
    folder = OUT/name
    folder.mkdir(exist_ok=True)
    assert all(len(h["features"])==width for r in rows for h in r["runners"])
    train,tune,_,test = split(rows)
    p = read("config/available_history_v3.json") if width==42 else POLICY
    prefix = "" if width==42 else "winner_"
    print("Fitting",name,width)
    model = fit(train,*(p[prefix+k] for k in ("l2","iterations","learning_rate")))
    temp = calibrate_temperature(tune,[probabilities(r,model) for r in tune])
    winner = dict(model=model,temperature=temp,features=width,fit_races=len(train))
    ranking = fit_ranker(add_truth(train,truth),add_truth(tune,truth),POLICY)
    files = dict(winner=winner,ranking=ranking)
    if width>42:
        files["dq"],files["context"] = context_fit(train,tune,model,temp,dq)
    for k,obj in files.items():
        save(folder/(k+".json"),obj)
    lock = {k+".json":sha(folder/(k+".json")) for k in files}
    save(folder/"frozen.json",dict(version="EQUAL_DISTANCE_"+name,features=width,
         model_hashes=lock,recommendations_allowed=False))
    losses, wins = [], []
    for r in test:
        if width>42:
            pred = full_prob(r,files)
        else:
            pred = {n:v**(1/temp) for n,v in probabilities(r,model).items()}
            pred = {n:v/sum(pred.values()) for n,v in pred.items()}
        assert abs(sum(pred.values())-1)<1e-7
        n = next(h["number"] for h in active(r) if h["won"])
        losses.append(-np.log(max(pred[n],1e-14)))
        wins.append(max(pred,key=pred.get)==n)
    stats = dict(test=len(test),winner_hits=int(sum(wins)),logloss=float(np.mean(losses)))
    print(name,stats)
    save(folder/"metrics.json",stats)
    return ranking

def dataset(rows):
    x = np.concatenate([features(r) for r in rows])
    sizes = np.asarray([len(active(r)) for r in rows])
    labels = np.zeros(len(x),dtype=int)
    for start,r in zip(np.r_[0,sizes.cumsum()[:-1]],rows):
        labels[start+np.asarray(r["true_top5_index"])] = np.arange(1,6)
    return x,sizes,labels,rows

def train_pair(train,tune,key,folder):
    k = int(key[0])
    order = key.endswith("O")
    def data(source):
        x,g,y,_ = source
        target = np.where((y>0)&(y<=k),k+1-y if order else 1,0)
        pool = Pool(x,label=target,group_id=np.repeat(np.arange(len(g)),g) if order else None)
        return pool,lgb.Dataset(x,label=target,group=g if order else None)
    a,b = data(train)
    av,bv = data(tune)
    cat = (CatBoostRanker if order else CatBoostClassifier)(
        loss_function="PairLogit" if order else "Logloss",iterations=450,depth=6,
        l2_leaf_reg=6,learning_rate=.065,random_seed=20261220,thread_count=2,
        allow_writing_files=False,verbose=False)
    cat.fit(a,eval_set=av,early_stopping_rounds=40,use_best_model=True)
    params = dict(objective="lambdarank" if order else "binary",num_leaves=23,
                  learning_rate=.045,min_data_in_leaf=120,lambda_l2=5,feature_fraction=.9,
                  seed=20261220,num_threads=2,verbosity=-1)
    if order:
        params.update(label_gain=list(range(k+1)),eval_at=[k],lambdarank_truncation_level=k+3)
    light = lgb.train(params,b,num_boost_round=500,valid_sets=[bv],
                      callbacks=[lgb.early_stopping(40,verbose=False)])
    cat.save_model(str(folder/(key+".cbm")))
    light.save_model(str(folder/(key+".txt")))
    print("Fit",key,"CatBoost",cat.tree_count_,"LightGBM",light.best_iteration)
    return cat,light

def evaluate(data,models,base):
    ranks,z = fusion.predict(data,models,base)
    labels = np.asarray([r["true_top5_index"] for r in data[3]])
    hits = {}
    for key,seq in ranks.items():
        target = labels[:,None,:int(key[0])]
        if key.endswith("D"):
            seq,target = np.sort(seq,axis=2),np.sort(target,axis=2)
        hits[key] = (seq==target).all(axis=2)
    return z,hits,ranks

def confidence(z,hits,ranks,rows,base):
    mean = z.mean(axis=0)
    sd = np.maximum(1e-8,z.std(axis=0))
    x = (z-mean)/sd
    # Regularized expected fraction of top-five runners recovered by Fusion.
    y = [len(set(seq)&set(r["true_top5_index"]))/5 for seq,r in zip(ranks["5D"][:,-1],rows)]
    coef = logistic(x,y,.02)
    scores = x@coef[1:]+coef[0]
    conf = dict(mean=mean.tolist(),sd=sd.tolist(),weights=coef[1:].tolist(),intercept=float(coef[0]),
                cutoffs={str(q):float(np.percentile(scores,100-q)) for q in (10,20,30,50)})
    # Shrink probability calibration toward the rank model for rare exact orders.
    sample = {key:[] for key in fusion.KEYS}
    for i,r in enumerate(rows):
        raw = np.asarray(base["coefficients"])@matrix_for(r,np.asarray(base["mean"]),np.asarray(base["scale"])).T
        w = strengths(raw,base["temperatures"])
        for key in fusion.KEYS:
            if key=="4O":
                seq = fusion.best(softmax(raw[None,:4,:],axis=2),4,True)[0].tolist()
            else:
                seq = ranks[key][i,0 if key=="5O" else -1].tolist()
            order = key.endswith("O")
            p = (ordered if order else unordered)(w,seq)
            truth = r["true_top5_index"][:len(seq)]
            ok = seq==truth if order else set(seq)==set(truth)
            if p<1-1e-9:
                sample[key].append((logit(np.clip(p,1e-10,1-1e-10)),float(ok)))
    cal = {}
    for k,pairs in sample.items():
        l,y = np.asarray(pairs).T
        def loss(v):
            t = l+v[0]+v[1]*(l+4)
            return np.sum(np.logaddexp(0.,t)-y*t)+5*v@v
        v = minimize(loss,np.zeros(2),method="L-BFGS-B",bounds=[(-3,3),(-.95,2)])
        assert v.success
        cal[k] = v.x.tolist()
    return conf,dict(scores=sorted(scores.tolist()),cal=cal)

def run_fusion(rows,truth,base):
    folder = OUT/"fusion"
    folder.mkdir(exist_ok=True)
    train,tune,cal,test = map(dataset,split(add_truth(rows,truth)))
    models = {k:train_pair(train,tune,k,folder) for k in fusion.KEYS}
    z,hits,ranks = evaluate(cal,models,base)
    conf,ref = confidence(z,hits,ranks,cal[3],base)
    save(folder/"ranking.json",base)
    lock = dict(train=len(train[3]),val=len(cal[3]),confidence=conf,
                hashes={p.name:sha(p) for p in folder.iterdir()})
    save(folder/"frozen.json",lock)
    save(OUT/"daily_percentiles.json",dict(ref,lock=sha(folder/"frozen.json")))
    fusion.BUNDLE = folder
    cats,ranking,conf,_ = fusion.bundle()
    fusion.infer(test[3][0],cats,ranking,conf)
    z,hits,_ = evaluate(test,cats,ranking)
    summary = dict(n=len(test[3]),hits={k:dict(zip(fusion.NAMES,v.sum(axis=0).tolist())) for k,v in hits.items()})
    save(folder/"metrics.json",summary)
    print("Fusion backtest",summary)

def main():
    with open("equal_frames.pkl","rb") as f:
        v3,rows,truth,dq = pickle.load(f)
    sport(v3,42,truth,dq,"v3")
    del v3
    v4 = [dict(r,runners=[dict(h,features=h["features"][:47]) for h in r["runners"]]) for r in rows]
    sport(v4,47,truth,dq,"v4")
    del v4
    base = sport(rows,50,truth,dq,"full50")
    run_fusion(rows,truth,base)
    save(OUT/"complete.json",dict(dates=DATES,hashes={str(p):sha(p) for p in OUT.rglob("*") if p.is_file()}))
    print("All candidates trained and verified")

if __name__=="__main__":
    main()
