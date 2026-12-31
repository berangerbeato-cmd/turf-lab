"""Paired exploratory analysis. Run only on freshly generated local data."""
from catboost import CatBoostClassifier, CatBoostRanker
from lightgbm import LGBMClassifier, LGBMRanker
import numpy as np
import json

def trees(x, groups, top, k, ordered):
    y = np.zeros(len(x), dtype=int)
    for start, truth in zip(np.cumsum(groups)-groups, top, strict=True):
        y[start+np.array(truth[:k])] = np.arange(k,0,-1) if ordered else 1
    light = (LGBMRanker if ordered else LGBMClassifier)(
        n_estimators=180, learning_rate=.045, num_leaves=15, min_child_samples=80,
        random_state=42, n_jobs=3, verbosity=-1, deterministic=True, force_col_wise=True)
    cat = (CatBoostRanker if ordered else CatBoostClassifier)(
        iterations=180, learning_rate=.06, depth=6, random_seed=42, thread_count=3,
        verbose=False, allow_writing_files=False)
    light.fit(x,y,**({'group':groups} if ordered else {}))
    cat.fit(x,y,**({'group_id':np.repeat(np.arange(len(groups)),groups)} if ordered else {}))
    return light,cat

def choices(seq, l, c):
    ranks = np.stack([seq, np.argsort(-l,kind='stable'), np.argsort(-c,kind='stable')])
    score = (1/(3+np.argsort(ranks,axis=1))).mean(axis=0)
    return dict(Logit=seq,LightGBM=ranks[1],CatBoost=ranks[2],
                Fusion=np.argsort(-score,kind='stable'))

def metrics(pred,truth,k,ordered):
    return [int(list(pred[:k])==list(truth[:k]) if ordered else
                set(pred[:k])==set(truth[:k])),len(set(pred[:k])&set(truth[:k]))]

import pickle
from scipy.optimize import minimize_scalar
from scripts.train_stage_ranking_v2 import (
    features,
    active,
    transform,
    fit_choice,
    greedy,
)

_, rows, truth, _ = pickle.load(open("equal_frames.pkl", "rb"))
res, _ = pickle.load(open("extra.pkl", "rb"))
rows = sorted(
    [
        r
        for r in rows
        if "2023" <= r["date"] < "2026-10"
        and truth[r["race_id"]]
        and (r["date"] < "2026-04" or r["date"] >= "2026-07")
    ],
    key=lambda r: (r["date"], r["race_id"]),
)
a = sum(r["date"] < "2026" for r in rows)
b = sum(r["date"] < "2026-04" for r in rows)
sizes = np.array([len(active(r)) for r in rows])
starts = np.r_[0, sizes.cumsum()]
ids = [r["race_id"] for r in rows]
top = [
    [list(h["number"] for h in active(r)).index(i) for i in truth[r["race_id"]]]
    for r in rows
]
F = np.vstack([features(r) for r in rows])
R = np.vstack([res[k] for k in ids])
summary = {"n_train": a, "n_tune": b - a, "n_test": len(rows) - b}

assert (a,b-a,len(rows)-b)==(12356,1017,1093)
assert len(set(ids))==len(ids) and all(len(set(t))==5 for t in top)
assert F.shape[1]==50 and R.shape[1]==9
S={}
for key, A in [("control50", F), ("augmented59", np.c_[F, R])]:
    X = transform(
        A, np.nanmean(A[: starts[a]], 0), np.maximum(np.nanstd(A[: starts[a]], 0), 1e-4)
    )
    M = []
    for j in range(5):
        mask = np.ones(starts[b], bool)
        for i, t in enumerate(top[:b]):
            mask[starts[i] + np.array(t[:j], int)] = False
        win = np.array([t[j] - sum(x < t[j] for x in t[:j]) for t in top[:b]])
        Z = X[: starts[b]][mask]
        n = starts[a] - a * j
        coef, _ = fit_choice(Z[:n], sizes[:a] - j, win[:a], 0.01)
        z = Z[n:] @ coef
        idx = starts[a:b] - starts[a] - np.arange(b - a) * j
        z -= np.repeat(np.maximum.reduceat(z, idx), sizes[a:b] - j)

        def loss(t):
            return np.mean(
                np.log(np.add.reduceat(np.exp(z / t), idx)) - z[idx + win[a:]] / t
            )

        t = minimize_scalar(loss, bounds=(0.25, 4), method="bounded").x
        M.append(X[starts[b] :] @ coef / t)
        print(key, j, t)
    S[key] = np.split(np.stack(M), starts[b + 1 : -1] - starts[b], axis=1)

    suffix=str(A.shape[1])
    for task in ('5D','4D','4O','5O'):
        print(key,task,flush=True)
        k=int(task[0])
        ordered_task=task.endswith('O')
        light,cat=trees(A[:starts[a]], sizes[:a], top[:a], k, ordered_task)
        test=A[starts[b]:]
        ls=light.booster_.predict(test,raw_score=True,num_threads=3)
        cs=cat.predict(test,thread_count=3,**({} if ordered_task else {'prediction_type':'RawFormulaVal'}))
        assert np.isfinite(ls).all() and np.isfinite(cs).all()
        scores=summary.setdefault(task,{})
        for i,arr in enumerate(S[key]):
            sl=slice(starts[b+i]-starts[b],starts[b+i+1]-starts[b])
            seq=list(greedy(np.exp(arr-arr.max(axis=1,keepdims=True)),5))
            seq.extend(j for j in np.argsort(-arr[-1]) if j not in seq)
            for name,p in choices(seq,ls[sl],cs[sl]).items():
                scores.setdefault(name+suffix,[]).append(metrics(p,top[b+i],k,ordered_task))

days=np.unique([r['date'] for r in rows[b:]],return_inverse=True)[1].ravel()
rng=np.random.default_rng(42)
nd=int(days.max()+1)
ix=rng.integers(nd,size=(2000,nd))
den=np.bincount(days)[ix].sum(1)
for task in ('5D','4D','4O','5O'):
    data=summary[task]
    out={}
    for name,pairs in data.items():
        hit,common=np.array(pairs).T
        out[name]=dict(exact=int(hit.sum()),mean_overlap=float(common.mean()))
        if name.endswith('59'):
            diff=common-np.array(data[name[:-2]+'50'])[:,1]
            sims=np.bincount(days,weights=diff)[ix].sum(1)/den
            out[name]['delta_overlap_vs_50']=[float(diff.mean()),*np.quantile(sims,[.025,.975]).tolist()]
    summary[task]=out
print(json.dumps(summary,indent=2,allow_nan=False))
with open('fusion59.json','w') as f:
    json.dump(summary,f,indent=2,allow_nan=False)
