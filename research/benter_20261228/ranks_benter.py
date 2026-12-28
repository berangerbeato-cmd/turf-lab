"""Post-hoc ranking sensitivity. Same train/cal/test for 50 and 59."""

import numpy as np, pickle, json, hashlib
from scipy.optimize import minimize_scalar
from scripts.train_stage_ranking_v2 import (
    features,
    active,
    transform,
    fit_choice,
    greedy,
    unordered,
    ordered,
)

D, _, _ = pickle.load(open("scores.pkl", "rb"))
_, rows, truth, _ = pickle.load(open("equal_frames.pkl", "rb"))
res, _ = pickle.load(open("extra.pkl", "rb"))
rows = sorted(
    [
        r
        for r in rows
        if r["date"] >= "2023"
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
S = {"release50": [D[k]["rank"] for k in ids[b:]]}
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
stats = {}
for key, matrices in S.items():
    values = []
    for arr, t in zip(matrices, top[b:]):
        w = np.exp(arr - arr.max(axis=1, keepdims=True))
        z = greedy(w, 5)
        values.append(
            [
                -np.log(unordered(w, t)),
                -np.log(ordered(w, t)),
                int(set(z[:4]) == set(t[:4])),
                int(set(z) == set(t)),
                len(set(z) & set(t)),
                int(z[:4] == t[:4]),
                int(z == t),
            ]
        )
    x = stats[key] = np.array(values)
    summary[key] = dict(
        set_loss=x[:, 0].mean(),
        order_loss=x[:, 1].mean(),
        exact4=int(x[:, 2].sum()),
        exact5=int(x[:, 3].sum()),
        overlap=x[:, 4].mean(),
        ordered4=int(x[:, 5].sum()),
        ordered5=int(x[:, 6].sum()),
    )
days = np.unique([r["date"] for r in rows[b:]], return_inverse=True)[1]
ix = np.random.default_rng(42).integers(days.max() + 1, size=(2000, days.max() + 1))
for k in ["control50", "release50"]:
    diff = stats["augmented59"] - stats[k]
    summary["delta_vs_" + k] = {}
    for i, n in enumerate(["set_loss", "order_loss", "exact4", "exact5", "overlap"]):
        sims = np.bincount(days, weights=diff[:, i])[ix].sum(1) / np.bincount(days)[
            ix
        ].sum(1)
        summary["delta_vs_" + k][n] = [
            diff[:, i].mean(),
            *np.quantile(sims, [0.025, 0.975]),
        ]
print(summary)
json.dump(summary, open("rank_results.json", "w"), indent=2, allow_nan=False)
