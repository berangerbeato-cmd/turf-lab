"""Full50-Vincennes: offline sporting research with a strictly local fit.
The 50-input schema and chronological history reconstruction are unchanged.
All prior French harness observations can inform features; only Vincennes target
races enter fitting, calibration or evaluation. No live forecast or activation.
"""
import argparse
import gc
import hashlib
import json
import math
import subprocess
from collections import Counter
from pathlib import Path

import numpy as np

from scripts.v4_full50_research import (
    NAMES, rebuild, read_raw, scalar_features, bare47, dq_fit, dq_new,
    context, tilt, fit_tilt, baseline_v4, ranking_metrics,
)
from scripts.train_v4_full import fit_ranker, add_truth, rank_top5, read_original_v3_test
from turf_lab.fast_logit import fit as fit_sport
from turf_lab.available_history_research import calibrate_temperature
from turf_lab.full_history_evaluation import chronological, temper, score, paired
from turf_lab.pilot import active, probabilities
from turf_lab.ranking_research import finish
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_next_research import fit_context_temperatures, dq_label
from turf_lab.individual_history_check import venue_key

ROOT = Path("models/full50_vincennes_v1")
REPORT = Path("reports/full50_vincennes_v1")
REFERENCE = Path("models/v4_full50_research")
BASE_COMMIT = "18f4e51711b6cae47f38b504097c26d17545b3b6"
PERIODS = {
    "train": ("2022-03-02", "2024-12-31"),
    "calibration": ("2025-01-01", "2025-06-30"),
    "2025_H2": ("2025-07-01", "2025-12-31"),
    "2026_Jan_Sep": ("2026-01-01", "2026-09-30"),
}
MIN_RACES = {"train": 300, "calibration": 100, "2025_H2": 100, "2026_Jan_Sep": 100}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.write("\n")


def is_vincennes(row):
    return venue_key(row.get("venue", "")) == "VINCENNES"


def select(order, official):
    result = {}
    seen = set()
    for name, (start, end) in PERIODS.items():
        src = ("train" if name == "train" else "test" if name == "2026_Jan_Sep" else "validation")
        rows = []
        for r in order[src]:
            if not start <= r["date"] <= end:
                continue
            source = official[r["race_id"]]
            if venue_key(source["venue"]) != venue_key(r["venue"]):
                raise ValueError("Source venue mismatch: " + r["race_id"])
            if not is_vincennes(r):
                continue
            if r["race_id"] in seen or source["date"] != r["date"]:
                raise ValueError("Duplicate or source date mismatch")
            seen.add(r["race_id"])
            rows.append(r)
        if len(rows) < MIN_RACES[name]:
            raise ValueError(f"{name}: insufficient Vincennes races ({len(rows)})")
        result[name] = rows
    chronological(result["train"], result["calibration"], result["2025_H2"] + result["2026_Jan_Sep"])
    return result


def load_reference(manifest):
    lock = read(REFERENCE / "frozen.json")
    if (lock["version"] != "V4_50_FULL_SPORT_RESEARCH" or lock["features"] != 50
            or lock["recommendations_allowed"] is not False):
        raise ValueError("Wrong Full50 reference")
    if lock["dataset_hashes"] != {k: v["sha256"] for k, v in manifest["splits"].items()}:
        raise ValueError("Reference cohort changed")
    for f, h in lock["source_hashes"].items():
        if sha(f) != h:
            raise ValueError("Reference source changed: " + f)
    model = {}
    for f, h in lock["model_hashes"].items():
        if sha(REFERENCE / f) != h:
            raise ValueError("Reference model changed: " + f)
        model[Path(f).stem] = read(REFERENCE / f)
    return lock, model


def describe(rows):
    runners = [h for r in rows for h in active(r)]
    if not runners or any(len(h["features"]) != 50 for h in runners):
        raise ValueError("Not exactly 50 raw inputs")
    values = np.array([[np.nan if v is None else v for v in h["features"]] for h in runners])
    if np.isinf(values).any():
        raise ValueError("Infinite feature")
    return {
        "races": len(rows), "runners": len(runners),
        "first_date": min(r["date"] for r in rows), "last_date": max(r["date"] for r in rows),
        "venue_labels": dict(Counter(r["venue"] for r in rows)),
        "start_types": dict(Counter(r["start_type"] for r in rows)),
        "distances_m": dict(Counter(str(r["distance_m"]) for r in rows)),
        "known_counts_by_input": np.isfinite(values).sum(axis=0).tolist(),
        "constant_or_missing_inputs": [i+1 for i in range(50)
            if len(np.unique(values[np.isfinite(values[:,i]),i])) <= 1],
    }


def predict(rows, model):
    if any(not is_vincennes(r) for r in rows):
        raise ValueError("Vincennes model used outside Vincennes")
    return integrated(rows, model)


def integrated(rows, model):
    w = model["winner"]
    p = temper(rows, [probabilities(r, w["model"]) for r in rows], w["temperature"])
    return tilt(rows, context(rows, p, model["context"]["context"]),
                dq_new(rows, model["dq"]), model["context"]["dq_tilt"])


def rank_metrics(rows, model):
    seqs = [rank_top5(r, model) for r in rows]
    out = ranking_metrics(rows, seqs)
    for k in (3, 4, 5):
        exact = 0
        for r, seq in zip(rows, seqs):
            nums = [h["number"] for h in active(r)]
            truth = [nums[i] for i in r["true_top5_index"]]
            exact += seq[:k] == truth[:k]
        out[str(k)]["ordered_exact_count"] = exact
        out[str(k)]["ordered_exact_rate"] = exact / len(rows)
    return out


def dq_metrics(rows, official, model):
    pred = dq_new(rows, model)
    y, p = [], []
    for r in rows:
        by = {v["numPmu"]: v for v in official[r["race_id"]]["participants"]}
        for h in active(r):
            label = dq_label(by[h["number"]])
            if label is not None:
                y.append(label)
                p.append(pred[r["race_id"]][h["number"]])
    y, p = np.asarray(y), np.asarray(p)
    return {"runners": len(y), "observed_rate": float(y.mean()),
            "predicted_rate": float(p.mean()), "brier": float(np.mean((p-y)**2)),
            "log_loss": float(np.mean(-y*np.log(p)-(1-y)*np.log1p(-p)))}


def run():
    if ROOT.exists() or REPORT.exists():
        raise ValueError("Immutable version already exists; use a new version")
    order, records, manifest = rebuild()
    reference_lock, reference = load_reference(manifest)
    official = {r["race_id"]: r for r in records}
    if len(official) != len(records):
        raise ValueError("Duplicate official IDs")
    selected = select(order, official)
    del order
    raw = read_raw(records)
    scalar_features(selected, raw)  # all prior tracks retained, daily boundaries unchanged
    del raw, records
    gc.collect()
    stats = {name: describe(rows) for name, rows in selected.items()}
    for name, item in stats.items():
        print("VINCENNES", name, item["races"], item["runners"], flush=True)
    truth = {r["race_id"]: finish(official[r["race_id"]]["participants"])
             for rows in selected.values() for r in rows}
    rank_rows = {name: add_truth(rows, truth) for name, rows in selected.items()}
    for name, rows in rank_rows.items():
        stats[name]["verified_top5_races"] = len(rows)
        if len(rows) < MIN_RACES[name]:
            raise ValueError("Insufficient verified Top5 in " + name)
    save(REPORT / "data_audit.json", stats)
    train, cal = selected["train"], selected["calibration"]
    policy = read("config/v4_multifeature_training.json")
    w = fit_sport(train, policy["winner_l2"], policy["winner_iterations"], policy["winner_learning_rate"])
    temp = calibrate_temperature(cal, [probabilities(r, w) for r in cal])
    winner = {"model": w, "temperature": temp, "features": 50, "new_features": NAMES}
    ranking = fit_ranker(rank_rows["train"], rank_rows["calibration"], policy)
    dq = dq_fit(train, official, w["transform"])
    p = temper(cal, [probabilities(r, w) for r in cal], temp)
    ctx = fit_context_temperatures(cal, p)
    c = fit_tilt(cal, context(cal, p, ctx), dq_new(cal, dq))
    model = {"winner": winner, "ranking": ranking, "dq": dq, "context": {"context": ctx, "dq_tilt": c}}
    assert len(w["transform"]["mean"]) == len(ranking["mean"]) == dq["features"] == 50
    assert len(w["weights"]) == 100 and len(ranking["coefficients"]) == 5
    assert all(len(v) == 100 for v in ranking["coefficients"]) and len(dq["weights"]) == 101
    for name, part in model.items():
        save(ROOT / (name + ".json"), part)
    lock = {
        "version": "FULL50_VINCENNES_V1", "status": "FROZEN_RESEARCH_NOT_ACTIVATED",
        "venue": "VINCENNES", "discipline": "ATTELE", "features": 50,
        "new_features": NAMES, "periods": PERIODS,
        "source_commit": BASE_COMMIT,
        "training_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "dataset_hashes": reference_lock["dataset_hashes"],
        "reference_lock_sha256": sha(REFERENCE / "frozen.json"),
        "source_hashes": {f: sha(f) for f in (str(Path(__file__)),
            "scripts/v4_full50_research.py", "scripts/janus_model_evaluation.py",
            "scripts/v4_enriched_research.py", "config/v4_multifeature_training.json")},
        "model_hashes": {name + ".json": sha(ROOT / (name + ".json")) for name in model},
        "training_history": "Vincennes target outcomes only; input histories can use strictly earlier dates on all tracks",
        "production_changed": False, "recommendations_allowed": False,
    }
    save(ROOT / "frozen.json", lock)
    print("VINCENNES_FROZEN", lock["model_hashes"], flush=True)
    v4, _ = frozen()
    v3 = read_original_v3_test()
    evaluation = {}
    for name in ("2025_H2", "2026_Jan_Sep"):
        rows = selected[name]
        old = [bare47(r) for r in rows]
        p0, p1, p4 = integrated(rows, reference), predict(rows, model), baseline_v4(old)
        refs = {"FULL50_GLOBAL": p0, "FULL50_VINCENNES": p1, "V4": p4}
        if name == "2026_Jan_Sep":
            refs["V3"] = [v3[r["race_id"]] for r in rows]
        t50 = rank_rows[name]
        t47 = [bare47(r) for r in t50]
        evaluation[name] = {
            "races": len(rows),
            "winner": {n: score(rows, p) for n, p in refs.items()},
            "paired_global_to_local": paired(rows, p0, p1, repetitions=1000),
            "ranking": {"FULL50_GLOBAL": rank_metrics(t50, reference["ranking"]),
                        "FULL50_VINCENNES": rank_metrics(t50, ranking),
                        "V4": rank_metrics(t47, v4["ranking"])},
            "dq": {"FULL50_GLOBAL": dq_metrics(rows, official, reference["dq"]),
                   "FULL50_VINCENNES": dq_metrics(rows, official, dq)},
        }
        print("EVAL", name, {n: v["overall"]["log_loss"] for n,v in evaluation[name]["winner"].items()}, flush=True)
    save(REPORT / "evaluation.json", {
        "status": "COMPLETED_EXPLORATORY_NOT_ACTIVATED",
        "data": stats, "evaluation": evaluation, "model_lock": str(ROOT / "frozen.json"),
        "limitations": [
            "The same chronological periods as global Full50; 2025-H2 and 2026 Jan-Sep reused exploratory data, not independent.",
            "Archived feature declarations may not have verified publication times; archive excludes incomplete November 2024.",
            "Only PMU-listed verified harness data; no claim of complete coverage or guaranteed predictive gain.",
            "50 raw inputs plus internal missingness indicators. Local constant/missing inputs retained and audited.",
            "No market data, no operational predictions or promotion. Require forward independent validation.",
        ],
        "production_changed": False, "recommendations_allowed": False,
    })


def selftest():
    for value in ("VINCENNES", "Paris-Vincennes", "PARIS VINCENNES"):
        assert is_vincennes({"venue": value})
    for value in ("ENGHIEN", "VINCENNES-OTHER", None, ""):
        assert not is_vincennes({"venue": value})
    try:
        predict([{"venue": "ENGHIEN"}], {})
    except ValueError:
        pass
    else:
        raise AssertionError("Wrong-track inference not rejected")
    print("Venue scope self-test OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        selftest()
    else:
        run()
