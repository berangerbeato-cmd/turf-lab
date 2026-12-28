"""Research only. Run after scripts.equal_distance_data, from the pinned Turf Lab checkout."""

import pickle, json, gzip, math
from pathlib import Path
import numpy as np
from turf_lab.pilot import active
from collections import defaultdict, Counter
from itertools import groupby
from turf_lab.stage_ranking import fit_choice
from scripts.train_stage_ranking_v2 import features, transform
from scripts.full50_prospective import desc
from scipy.special import expit

_, rows, truth, _ = pickle.load(open("equal_frames.pkl", "rb"))
rows.sort(key=lambda r: (r["date"], r["race_id"]))
assert set(r["race_id"] for r in rows) == set(
    json.load(open("models/equal_50849480651/scope.json"))["targets"]
)


def winner(r):
    a = [i for i, h in enumerate(active(r)) if h["won"]]
    assert len(a) == 1
    return a[0]


warm = [r for r in rows if r["date"] < "2023"]
f = np.vstack([features(r) for r in warm])
mu = np.nanmean(f, axis=0)
sd = np.maximum(np.nanstd(f, axis=0), 0.001)
coef, _ = fit_choice(
    transform(f, mu, sd),
    np.array([len(active(r)) for r in warm]),
    [winner(r) for r in warm],
)
history = defaultdict(list)
res = {}
market = {}
counts = Counter()
for day, rr in groupby(rows, lambda r: r["date"]):
    if day < "2023":
        continue
    pending = []
    for r in rr:
        rid = r["race_id"]
        hs = active(r)
        n = len(hs)
        obj = json.loads(
            gzip.decompress(
                Path(
                    "data/month_" + day[:7] + "/races/" + rid + ".json.gz"
                ).read_bytes()
            )
        )
        assert rid == obj["race_id"]
        ps = {
            p["numPmu"]: p for p in obj["participants"] if p["statut"] != "NON_PARTANT"
        }
        assert set(ps) == {h["number"] for h in hs}
        sc = transform(features(r), mu, sd) @ coef
        predicted = (expit(sc[:, None] - sc[None, :]).sum(1) - 0.5) / (n - 1)
        dist = obj["distance_m"]
        cl = desc(obj)[1]
        pos = np.array([ps[h["number"]].get("ordreArrivee") or n + 1 for h in hs])
        obs = (
            (pos[:, None] < pos).sum(1) + 0.5 * ((pos[:, None] == pos).sum(1) - 1)
        ) / (n - 1)
        extra = []
        for i, h in enumerate(hs):
            p = ps[h["number"]]
            key = h["horse_id"]
            ctx = (
                dist,
                obj["venue"],
                obj["start_type"],
                p.get("driver"),
                p.get("deferre"),
                obj["course"].get("corde"),
                cl,
            )
            hist = history.get(key, []) if key else []
            base = sum(x for x, _ in hist) / (len(hist) + 5)
            new = [base, sum(x for x, _ in hist[-4:]) / (min(len(hist), 4) + 3)]
            for j, val in enumerate(ctx):
                z = [
                    x
                    for x, c in hist
                    if val is not None
                    and c[j] != None
                    and (abs(c[j] - val) <= 150 if j == 0 else c[j] == val)
                ]
                new.append((sum(z) - len(z) * base) / (len(z) + 5))
            extra.append(new)
            if key:
                pending.append((key, (float(obs[i] - predicted[i]), ctx)))
        res[rid] = extra
        if day < "2026":
            continue
        market[rid] = {}
        for label, field, lag in [
            ("ref", "dernierRapportReference", 300),
            ("direct", "dernierRapportDirect", 0),
        ]:
            quotes = [ps[h["number"]].get(field) or {} for h in hs]
            if all(
                q.get("typePari") == "SIMPLE_GAGNANT"
                and q.get("numPmu1") == h["number"]
                and (q.get("rapport") or 0) > 1
                and q.get("dateRapport")
                and 1000 * lag
                < obj["scheduled_start_ms"] - q["dateRapport"]
                <= 86400000
                for h, q in zip(hs, quotes)
            ):
                m = 1 / np.array([q["rapport"] for q in quotes])
                market[rid][label] = m / m.sum()
                counts[label] += 1
        if len(market[rid]) == 2:
            if not all(
                ps[h["number"]]["dernierRapportReference"]["dateRapport"]
                < ps[h["number"]]["dernierRapportDirect"]["dateRapport"]
                for h in hs
            ):
                del market[rid]["direct"]
            else:
                counts["paired"] += 1
    for key, x in pending:
        history[key].append(x)
print(len(warm), len(res), counts)
pickle.dump((res, market), open("extra.pkl", "wb"))
