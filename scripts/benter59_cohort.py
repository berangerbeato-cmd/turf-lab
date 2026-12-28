"""Separate paired prospective trial. Never write into daily or cohort 200."""

import gzip, json, sys, math
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
from scipy.special import expit, softmax
from scripts.equal_distance_cohort import (
    read,
    stamp,
    digest,
    archived,
    validate,
    History,
    verified_top5,
    distance_exclusion,
    RELEASE,
)
from scripts.daily_release import calculate, release
from scripts.full50_prospective import desc
from scripts.train_stage_ranking_v2 import features, active, transform
from turf_lab.stage_ranking import greedy, ordered, unordered, strengths

BASE = Path("models/benter59")
ROOT = Path("reports/benter59_500")
OUT = ROOT / "forecasts"
REPORT = ROOT / "summary.json"
LOCK = read("models/equal_" + RELEASE + "/complete.json")["hashes"]
MODEL = digest(BASE / "manifest.json")
NAMES = ("Full50", "Benter59")
TARGET = 500
START = "2026-12-28"


def residuals(hist, ctx):
    base = sum(x for x, _ in hist) / (len(hist) + 5)
    extra = [base, sum(x for x, _ in hist[-4:]) / (min(len(hist), 4) + 3)]
    for j, val in enumerate(ctx):
        z = [
            x
            for x, c in hist
            if val is not None
            and c[j] is not None
            and (abs(c[j] - val) <= 150 if j == 0 else c[j] == val)
        ]
        extra.append((sum(z) - len(z) * base) / (len(z) + 5))
    return extra


def context(r):
    by = {p["numPmu"]: p for p in r["participants"]}
    result = []
    for h in active(r):
        p = by[h["number"]]
        result.append(
            (
                h["horse_id"],
                [
                    r["distance_m"],
                    r["venue"],
                    r["start_type"],
                    p.get("driver"),
                    p.get("deferre"),
                    r["course"].get("corde"),
                    desc(r)[1],
                ],
            )
        )
    return result


def logits(x, name):
    mu, sd, w = map(np.asarray, read(BASE / (name + ".json")))
    return transform(x, mu, sd) @ w.T


def prior(day):
    # Only use earlier days already verified in a paired report. Deduplicate overlaps.
    with gzip.open(BASE / "history.json.gz") as f:
        history = json.load(f)
    sources = {}
    for path in [Path("reports/equal_distance_cohort/summary.json"), REPORT]:
        if path.exists():
            for row in read(path)["scored"]:
                if row["race_id"][:10] < day:
                    sources[row["race_id"]] = row
    hist = History()
    cache = {}
    used = 0
    for rid, row in sorted(sources.items()):
        s = read(row["source"])
        d = rid[:10]
        if d not in cache:
            cache[d] = hist.day(d)
        record = next((r for r in cache[d]["records"] if r["race_id"] == rid), None)
        if not record:
            continue
        pred = read(Path(s["source"]).parent / "prediction.json")
        if verified_top5(cache[d], pred, s["generated_at"])[0] != row["truth"]:
            continue
        _, _, r, _ = calculate(Path(s["source"]), s["extras"])
        sc = logits(features(r), "reference")
        n = len(sc)
        expected = (expit(sc[:, None] - sc[None, :]).sum(1) - 0.5) / (n - 1)
        pos = {
            p["numPmu"]: p.get("ordreArrivee") or n + 1 for p in record["participants"]
        }
        a = np.array([pos[h["number"]] for h in active(r)])
        obs = ((a[:, None] < a).sum(1) + 0.5 * ((a[:, None] == a).sum(1) - 1)) / (n - 1)
        for (key, ctx), v in zip(context(r), obs - expected, strict=True):
            if key:
                history.setdefault(key, []).append((float(v), ctx))
        used += 1
    return history, used


def forecast(s, history):
    out, _, r, _ = calculate(Path(s["source"]), s["extras"])
    nums = [h["number"] for h in active(r)]
    p = [out["FULL50"][i] for i in nums]
    if len(nums) < 5 or not np.allclose(
        p, [s["models"]["FULL50"][str(i)] for i in nums], rtol=1e-10, atol=1e-12
    ):
        raise ValueError("Full50 mismatch")
    x = features(r)
    m = release()["full50"]["ranking"]
    w = strengths(
        np.array(m["coefficients"])
        @ transform(x, np.array(m["mean"]), np.array(m["scale"])).T,
        m["temperatures"],
    )
    augmented = np.c_[
        x, [residuals(history.get(k, []) if k else [], ctx) for k, ctx in context(r)]
    ]
    q = softmax(logits(augmented, "win"))
    v = strengths(logits(augmented, "rank").T, np.ones(5))
    return dict(
        numbers=nums,
        Full50=dict(win=p, weights=w.tolist()),
        Benter59=dict(win=q.tolist(), weights=v.tolist()),
    )


def capture():
    now = datetime.now(timezone.utc)
    day = now.astimezone(ZoneInfo("Europe/Paris")).date().isoformat()
    if day < START:
        return
    pending = {}
    for path in sorted(
        Path("reports/daily_full50").glob(day + "/*/batch-*/status.json")
    ):
        s = read(path)
        rid = s["race_id"]
        dest = OUT / (rid + ".json")
        if dest.exists() or stamp(s["scheduled_start"]) <= now + timedelta(minutes=2):
            continue
        try:
            commit, *_ = validate(path, s, LOCK)
        except ValueError as exc:
            print("Ineligible", path, exc)
            continue
        candidate = (commit, str(path))
        pending[rid] = min(candidate, pending.get(rid, candidate))
    if not pending:
        return
    history, used = prior(day)
    OUT.mkdir(parents=True, exist_ok=True)
    for rid, (_, path) in sorted(pending.items()):
        s = read(path)
        f = forecast(s, history)
        now = datetime.now(timezone.utc)
        if now + timedelta(minutes=2) >= stamp(s["scheduled_start"]):
            continue
        f.update(
            race_id=rid,
            start=s["scheduled_start"],
            generated=now.isoformat(),
            source=path,
            source_hash=digest(path),
            model=MODEL,
            prior_updates=used,
        )
        with (OUT / (rid + ".json")).open("x") as fp:
            json.dump(f, fp, allow_nan=False)
        print("Paired", rid, used)


def metrics(f, truth):
    t = [f["numbers"].index(n) for n in truth]
    result = {}
    for name in NAMES:
        p = np.asarray(f[name]["win"])
        w = np.asarray(f[name]["weights"])
        if (
            w.shape != (5, len(f["numbers"]))
            or len(p) != w.shape[1]
            or not np.isclose(p.sum(), 1)
            or not np.all(p > 0)
            or not np.all(w > 0)
        ):
            raise ValueError("Invalid distribution")
        pick = greedy(w, 5)
        stats = dict(
            win_hit=int(np.argmax(p) == t[0]),
            win_loss=-math.log(p[t[0]]),
            overlap5=len(set(t) & set(pick)),
        )
        for k in (4, 5):
            for mode, fn in [("O", ordered), ("D", unordered)]:
                label = str(k) + mode
                stats[label] = int(
                    pick[:k] == t[:k] if mode == "O" else set(pick[:k]) == set(t[:k])
                )
                stats[label + "_loss"] = -math.log(fn(w, t[:k]))
        result[name] = stats
    return result


def aggregate(rows):
    if not rows:
        return {}
    return {
        name: {
            k: sum(r["metrics"][name][k] for r in rows)
            / (len(rows) if k.endswith("_loss") or k == "overlap5" else 1)
            for k in rows[0]["metrics"][name]
        }
        for name in NAMES
    }


def score():
    hist = History()
    cache = {}
    rows = []
    pending = []
    excluded = []
    for path in sorted(OUT.glob("*.json")):
        f = read(path)
        rid = path.stem
        try:
            commit = archived(path)
            src = Path(f["source"])
            s = read(src)
            earlier, pred, *_ = validate(src, s, LOCK)
            if (
                rid != s["race_id"]
                or rid != f["race_id"]
                or rid[:10] < START
                or f["model"] != MODEL
                or f["source_hash"] != digest(src)
                or s["scheduled_start"] != f["start"]
                or not earlier
                <= stamp(f["generated"]).replace(microsecond=0)
                <= commit
                < stamp(f["start"])
            ):
                raise ValueError("Invalid or late forecast")
            d = rid[:10]
            if d not in cache:
                cache[d] = hist.day(d)
            truth, reason = verified_top5(cache[d], pred, commit.isoformat())
            if truth is None:
                if reason == "AWAITING_VERIFIED_RESULT":
                    pending.append(dict(race_id=rid, start=f["start"]))
                    continue
                raise ValueError(reason)
            record = next(r for r in cache[d]["records"] if r["race_id"] == rid)
            if distance_exclusion(record["course"], record["participants"]):
                raise ValueError("Official distance mismatch")
            rows.append(
                dict(
                    race_id=rid,
                    start=f["start"],
                    source=str(src),
                    truth=truth,
                    metrics=metrics(f, truth),
                )
            )
        except ValueError as exc:
            excluded.append(dict(race_id=rid, reason=str(exc)))
    key = lambda r: (stamp(r["start"]), r["race_id"])
    rows.sort(key=key)
    rows = rows[:TARGET]
    stable = sum(all(key(row) < key(p) for p in pending) for row in rows)
    report = dict(
        start=START,
        target=TARGET,
        release=RELEASE,
        model=MODEL,
        captured=len(list(OUT.glob("*.json"))),
        verified=len(rows),
        complete=stable == TARGET,
        overall=aggregate(rows),
        checkpoints={
            str(n): aggregate(rows[:n]) for n in (50, 100, 200, 500) if stable >= n
        },
        pending=pending,
        excluded=excluded,
        scored=rows,
    )
    ROOT.mkdir(exist_ok=True, parents=True)
    REPORT.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print("Verified", len(rows), "pending", len(pending), "excluded", len(excluded))


if __name__ == "__main__":
    if not REPORT.exists() or not read(REPORT)["complete"]:
        for name, expected in read(BASE / "manifest.json").items():
            if digest(BASE / name) != expected:
                raise ValueError(name)
        {"capture": capture, "score": score}[sys.argv[1]]()
