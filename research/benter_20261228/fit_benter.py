"""Common inputs, 2023-25 training, Q1 2026 temperature, Q2 combination, Q3 evaluation."""

import numpy as np, pickle, json, hashlib
from pathlib import Path
from scipy.optimize import minimize_scalar
from scipy.special import softmax
from scripts.train_stage_ranking_v2 import (
    features,
    transform,
    fit_choice,
    active,
    probabilities,
)
from scripts.full50_prospective import full_prob
from scripts.train_v4_full import matrix_for
from catboost import CatBoostClassifier
from lightgbm import LGBMClassifier

v3, rows, truth, _ = pickle.load(open("equal_frames.pkl", "rb"))
res, market = pickle.load(open("extra.pkl", "rb"))
base = Path("models/equal_50849480651")
rows = sorted(
    [r for r in rows if r["date"] >= "2023"], key=lambda r: (r["date"], r["race_id"])
)
train = [r for r in rows if r["date"] < "2026"]
evals = rows[len(train) :]
v3 = {r["race_id"]: r for r in v3 if r["date"] >= "2026"}
N = len(train)
length = np.array([len(active(r)) for r in rows])
at = np.r_[0, length.cumsum()]
win = np.array([next(i for i, h in enumerate(active(r)) if h["won"]) for r in rows])
D = {}
for j, r in enumerate(evals, N):
    rid = r["race_id"]
    nums = [h["number"] for h in active(r)]
    D[rid] = dict(
        day=r["date"],
        winner=win[j],
        top=[nums.index(i) for i in truth[rid]] if truth[rid] else [],
        nums=nums,
        scores={},
        market=market[rid],
    )
    if D[rid]["top"]:
        assert D[rid]["top"][0] == win[j]
for key in ("v3", "v4", "full50"):
    folder = base / key
    lock = json.load(open(folder / "frozen.json"))
    m = {}
    for f, h in lock["model_hashes"].items():
        assert hashlib.sha256((folder / f).read_bytes()).hexdigest() == h
        m[f.split(".")[0]] = json.load(open(folder / f))
    for r in evals:
        rid = r["race_id"]
        info = D[rid]
        if key == "v3":
            p = probabilities(v3[rid], m["winner"]["model"])
            prob = softmax(
                np.log([p[i] for i in info["nums"]]) / m["winner"]["temperature"]
            )
        else:
            rr = dict(
                r,
                runners=[
                    dict(h, features=h["features"][: m["winner"]["features"]])
                    for h in r["runners"]
                ],
            )
            p = full_prob(rr, m)
            prob = np.array([p[i] for i in info["nums"]])
            if key == "full50":
                rank = m["ranking"]
                info["rank"] = (
                    np.array(rank["coefficients"])
                    @ matrix_for(rr, np.array(rank["mean"]), np.array(rank["scale"])).T
                    / np.array(rank["temperatures"])[:, None]
                )
        info["scores"][key] = prob
    test = [v for v in D.values() if v["day"] >= "2026-07"]
    loss = np.mean([-np.log(v["scores"][key][v["winner"]]) for v in test])
    print(key, len(test), loss)
    assert abs(loss - json.load(open(folder / "metrics.json"))["logloss"]) < 1e-6
F = np.vstack([features(r) for r in rows])
R = np.vstack([res[r["race_id"]] for r in rows])
assert F.shape[1] == 50 and R.shape[1] == 9
cut = at[N]
y = np.zeros(cut, int)
y[at[:N] + win[:N]] = 1
tune = sum(r["date"] < "2026-04" for r in evals)
temps = {}
for suffix, A in [("", F), ("_res", np.c_[F, R])]:
    X = transform(A, np.nanmean(A[:cut], 0), np.maximum(np.nanstd(A[:cut], 0), 1e-4))
    for model in ["logit", "lightgbm", "catboost"]:
        key = model + suffix
        if model == "logit":
            coef, _ = fit_choice(X[:cut], length[:N], win[:N])
            pred = X[cut:] @ coef
        elif model == "lightgbm":
            clf = LGBMClassifier(
                n_estimators=180,
                learning_rate=0.045,
                num_leaves=15,
                min_child_samples=80,
                random_state=42,
                n_jobs=3,
                verbosity=-1,
                deterministic=True,
                force_col_wise=True,
            )
            clf.fit(X[:cut], y)
            pred = clf.booster_.predict(X[cut:], raw_score=True, num_threads=3)
        else:
            clf = CatBoostClassifier(
                iterations=180,
                learning_rate=0.06,
                depth=6,
                random_seed=42,
                thread_count=3,
                verbose=False,
                allow_writing_files=False,
            )
            clf.fit(X[:cut], y)
            pred = clf.predict(X[cut:], prediction_type="RawFormulaVal", thread_count=3)
        slices = np.split(pred, at[N + 1 : -1] - cut)

        def obj(t):
            return np.mean(
                [
                    -np.log(softmax(z / t)[w])
                    for z, w in zip(slices[:tune], win[N : N + tune])
                ]
            )

        t = minimize_scalar(obj, bounds=(0.25, 4), method="bounded").x
        temps[key] = float(t)
        for v, z in zip(D.values(), slices):
            v["scores"][key] = softmax(z / t)
        print(key, t)
print(N, tune, len(D))
pickle.dump((D, temps, N), open("scores.pkl", "wb"))
