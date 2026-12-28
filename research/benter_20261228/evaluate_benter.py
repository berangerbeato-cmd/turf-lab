"""Exploratory paired diagnostics by race. No writes to operational paths."""

import pickle, numpy as np, json, csv
from scipy.special import softmax
from scipy.optimize import minimize_scalar, minimize
from turf_lab.stage_ranking import greedy, ordered, unordered
from collections import defaultdict

D, temps, N = pickle.load(open("scores.pkl", "rb"))
for k, v in D.items():
    v["id"] = k
    for p in list(v["scores"].values()) + list(v["market"].values()):
        assert min(p) > 0 and abs(sum(p) - 1) < 1e-6
    p = v["scores"]["full50"]
    v["disp"] = float(1 + p @ np.log(p) / np.log(len(p)))
cal = [v for v in D.values() if "2026-04" <= v["day"] < "2026-07"]
test = [v for v in D.values() if v["day"] >= "2026-07"]
assert len(test) == 1113
out = {
    "fit_races": N,
    "temperatures": temps,
    "calibration": len(cal),
    "test": len(test),
}
rng = np.random.default_rng(42)


def metric(rows, x):
    x = np.array(x)
    days = np.unique([r["day"] for r in rows], return_inverse=True)[1]
    sums = np.bincount(days, weights=x)
    counts = np.bincount(days)
    idx = rng.integers(len(sums), size=(2000, len(sums)))
    return [
        float(x.mean()),
        *map(float, np.quantile(sums[idx].sum(1) / counts[idx].sum(1), [0.025, 0.975])),
    ]


def performance(rs, ps):
    return dict(
        n=len(rs),
        loss=float(np.mean([-np.log(p[r["winner"]]) for r, p in zip(rs, ps)])),
        hits=int(sum(p.argmax() == r["winner"] for r, p in zip(rs, ps))),
    )


scores = list(test[0]["scores"])
out["winner"] = {k: performance(test, [v["scores"][k] for v in test]) for k in scores}


def compare(a, b):
    return metric(
        test,
        [
            np.log(v["scores"][b][v["winner"]] / v["scores"][a][v["winner"]])
            for v in test
        ],
    )


out["delta_loss_95_day"] = {
    a + " vs " + b: compare(a, b)
    for a, b in [(k, "full50") for k in scores if k != "full50"]
    + [(k + "_res", k) for k in ["logit", "lightgbm", "catboost"]]
}


def sl(v, j, b):
    p = v["scores"]["full50"]
    q = [i for i in range(len(p)) if i not in v["top"][:j]]
    return -np.log(softmax(np.log(p[q]) * b)[q.index(v["top"][j])])


def fit(rs):
    return [1.0] + [
        float(
            minimize_scalar(
                lambda b: np.mean([sl(v, j, b) for v in rs]),
                bounds=(0.05, 2),
                method="bounded",
            ).x
        )
        for j in range(1, 5)
    ]


C = [r for r in cal if r["top"]]
T = [r for r in test if r["top"]]
beta = fit(C)
med = float(np.median([r["disp"] for r in C]))
groups = [fit([v for v in C if int(v["disp"] > med) == j]) for j in range(2)]
out.update(
    harville=beta,
    dispersion_median=med,
    split_exponents=groups,
    rank_n=len(T),
    rank_cal=len(C),
)
data = defaultdict(list)
for r in T:
    p = r["scores"]["full50"]
    for name, logits in [
        ("simple", np.tile(np.log(p), (5, 1))),
        ("corrige", np.outer(beta, np.log(p))),
        ("dispersion", np.outer(groups[int(r["disp"] > med)], np.log(p))),
        ("full50_stages", r["rank"]),
    ]:
        w = np.exp(logits - logits.max(axis=1, keepdims=True))
        z = greedy(w, 5)
        t = r["top"]
        data[name].append(
            [
                -np.log(ordered(w, t)),
                -np.log(unordered(w, t)),
                int(set(z[:4]) == set(t[:4])),
                int(set(z) == set(t)),
                len(set(z) & set(t)),
                int(z[:4] == t[:4]),
                int(z == t),
            ]
        )
out["ranks"] = {}
for key, rows in data.items():
    x = np.array(rows)
    out["ranks"][key] = dict(
        order_loss=x[:, 0].mean(),
        set_loss=x[:, 1].mean(),
        exact4=int(x[:, 2].sum()),
        exact5=int(x[:, 3].sum()),
        overlap=x[:, 4].mean(),
        ordered4=int(x[:, 5].sum()),
        ordered5=int(x[:, 6].sum()),
        delta_set_vs_stages=metric(T, x[:, 1] - np.array(data["full50_stages"])[:, 1]),
        delta_set_vs_plain=metric(T, x[:, 1] - np.array(data["simple"])[:, 1]),
    )
print("Ranks", out["ranks"])


def mix(v, k, b):
    return softmax(b[0] * np.log(v["scores"][k]) + b[1] * np.log(v["market"]["ref"]))


def mkt():
    A = [v for v in cal if "ref" in v["market"]]
    B = [v for v in test if "ref" in v["market"]]
    o = dict(
        cal=len(A),
        test=len(B),
        two_dates_cal=sum(len(v["market"]) == 2 for v in A),
        two_dates_test=sum(len(v["market"]) == 2 for v in B),
    )
    if len(A) < 100 or len(B) < 100:
        return o
    o["raw"] = performance(B, [v["market"]["ref"] for v in B])

    def optim(k, bounds):
        f = lambda b: np.mean([-np.log(mix(v, k, b)[v["winner"]]) for v in A])
        a = minimize(f, [bounds[0][1] / 4, 1], bounds=bounds)
        assert a.success
        return a.x

    mb = optim("full50", [(0, 0), (0, 4)])
    m = [mix(v, "full50", mb) for v in B]
    o["market_only"] = dict(**performance(B, m), beta=mb.tolist())
    for k in scores:
        b = optim(k, [(0, 4), (0, 4)])
        p = [mix(v, k, b) for v in B]
        o[k] = dict(
            **performance(B, p),
            beta=b.tolist(),
            gain=metric(
                B, [np.log(u[v["winner"]] / w[v["winner"]]) for v, u, w in zip(B, p, m)]
            )
        )
        if k == "full50":
            grp = defaultdict(list)
            for v, u in zip(B, p):
                sport = v["scores"][k]
                ref = v["market"]["ref"]
                for i, (s, r, c) in enumerate(zip(sport, ref, u)):
                    grp["sport>ref" if s > r else "sport<=ref"].append(
                        (s, r, c, int(i == v["winner"]))
                    )
            o["disagreement"] = {
                g: [len(t), *np.mean(t, axis=0).tolist()] for g, t in grp.items()
            }
    A = [v for v in A if len(v["market"]) == 2]
    B = [v for v in B if len(v["market"]) == 2]
    if len(B) >= 100 and len(A) >= 100:

        def dyn(v, b):
            d = np.log(v["market"]["direct"])
            return softmax(b[0] * d + b[1] * (d - np.log(v["market"]["ref"])))

        def fitdyn(bounds):
            a = minimize(
                lambda b: np.mean([-np.log(dyn(v, b)[v["winner"]]) for v in A]),
                [1, 0],
                bounds=[(0, 4), bounds],
            )
            assert a.success
            return [dyn(v, a.x) for v in B]

        a = fitdyn((0, 0))
        b = fitdyn((-2, 2))
        o["motion_gain"] = metric(
            B, [np.log(y[v["winner"]] / x[v["winner"]]) for v, x, y in zip(B, a, b)]
        )
    return o


out["market"] = mkt()
json.dump(out, open("results.json", "w"), indent=2, allow_nan=False)
with open("test.csv", "w") as f:
    w = csv.writer(f)
    w.writerow(
        ["course", "gagnant", "position_1_5", "reference", "deux_instants"]
        + ["p_gagnant_" + k for k in scores]
    )
    for v in test:
        w.writerow(
            [
                v["id"],
                v["nums"][v["winner"]],
                ",".join(str(v["nums"][i]) for i in v["top"]),
                int("ref" in v["market"]),
                int(len(v["market"]) == 2),
            ]
            + [v["scores"][k][v["winner"]] for k in scores]
        )
