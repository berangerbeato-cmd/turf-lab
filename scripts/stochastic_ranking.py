"""STOCHASTIC RANKING V1: aggregate offline stability experiment.
No market data, no live inference, no recommendations, no Full50 refit.
Frozen stage-specific scores, near-tie-only shared Gaussian perturbations.
"""
import argparse
import gc
import hashlib
import json
import math
from collections import defaultdict
from datetime import date
from itertools import groupby
from pathlib import Path

import numpy as np

from scripts.v4_full50_research import rebuild, read_raw, scalar_features
from scripts.train_v4_full import add_truth, rank_top5
from scripts.train_stage_ranking_v2 import features as stage_features, transform
from turf_lab.pilot import active
from turf_lab.ranking_research import finish
from turf_lab.stage_ranking import greedy, strengths

ROOT = Path("reports/stochastic_ranking_v1")
MODEL = Path("models/v4_full50_research")
GAP = .20
SIGMAS = (.05, .12, .24)
CAL_DRAWS = 1024
TEST_DRAWS = 10000
PRIOR_VAR = 1/12
PRIOR_N = 10
SEED = 20261216
KS = (3, 4, 5)
SOURCE = "18f4e51711b6cae47f38b504097c26d17545b3b6"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def read(p):
    return json.loads(Path(p).read_text())


def save(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("x") as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.write("\n")


def frozen_ranker(manifest):
    lock = read(MODEL / "frozen.json")
    if lock["version"] != "V4_50_FULL_SPORT_RESEARCH" or lock["features"] != 50:
        raise ValueError("Wrong baseline")
    if lock["dataset_hashes"] != {k: v["sha256"] for k, v in manifest["splits"].items()}:
        raise ValueError("Frozen cohort mismatch")
    for f, h in lock["source_hashes"].items():
        if sha(f) != h:
            raise ValueError("Source digest mismatch: " + f)
    for f, h in lock["model_hashes"].items():
        if sha(MODEL / f) != h:
            raise ValueError("Model digest mismatch: " + f)
    return lock, read(MODEL / "ranking.json")


def update(state, value):
    n, mean, m2 = state
    n += 1
    delta = value - mean
    mean += delta/n
    return n, mean, m2 + delta*(value-mean)


def prior_scale(state):
    n, _, m2 = state
    var = (m2 + PRIOR_N*PRIOR_VAR)/(max(0,n-1)+PRIOR_N)
    return float(np.clip(math.sqrt(var / PRIOR_VAR), .60, 1.60))


def prior_regularities(targets, raw):
    """Prior-day-only observed normalized finish variance. DQ = 0, missing skipped.
    Shared prior makes new/low-history horses neutral rather than falsely certain.
    """
    lookup = {r["race_id"]: r for rows in targets.values() for r in rows}
    states = defaultdict(lambda: (0, 0., 0.))
    out = {}
    seen = set()
    for day, entries in groupby(raw, key=lambda r: r["date"]):
        batch = list(entries)
        for r in batch:
            rid = r["race_id"]
            if rid not in lookup:
                continue
            if rid in seen or day != lookup[rid]["date"]:
                raise ValueError("Repeated or date-mismatched target")
            seen.add(rid)
            hs = active(lookup[rid])
            out[rid] = (np.array([prior_scale(states[h["horse_id"]]) for h in hs]),
                        np.array([states[h["horse_id"]][0] for h in hs]))
        for r in batch:
            ps = [p for p in r["participants"] if p["status"] != "NON_PARTANT"]
            n = len(ps)
            if n < 2:
                continue
            for p in ps:
                rank, incident = p["rank"], p["incident"]
                if incident.startswith("DISQUALIFIE") or incident == "DISTANCE":
                    value = 0.
                elif type(rank) is int and 1 <= rank <= n:
                    value = (n-rank)/(n-1)
                else:
                    continue
                h = p["horse"]
                states[h] = update(states[h], value)
    if set(out) != set(lookup):
        raise ValueError("Missing prior-day feature")
    return out


def race_seed(rid):
    return SEED + int.from_bytes(hashlib.sha256(rid.encode()).digest()[:4], "big")


def score_matrix(r, ranker):
    if any(len(h["features"]) != 50 for h in active(r)):
        raise ValueError("Expected 50 raw inputs")
    x = transform(stage_features(r), np.array(ranker["mean"]), np.array(ranker["scale"]))
    raw = np.asarray(ranker["coefficients"]) @ x.T
    t = np.asarray(ranker["temperatures"])
    s = raw/t[:,None]
    baseline = np.array(greedy(strengths(raw,t),5), dtype=np.int64)
    nums = [h["number"] for h in active(r)]
    if [nums[i] for i in baseline] != rank_top5(r, ranker):
        raise ValueError("Frozen rank replay mismatch")
    return s, baseline


def near_margin(scores, baseline):
    available = np.ones(scores.shape[1], dtype=bool)
    margins = []
    for stage, chosen in enumerate(baseline):
        available[chosen] = False
        rest = scores[stage,available]
        margins.append(float(scores[stage,chosen]-rest.max()) if len(rest) else math.inf)
    return min(margins)


def simulate(scores, baseline, scale, sigma, count, seed, gap=GAP):
    """Share one perturbation per horse across ranks. Only choose among remaining
    runners whose unperturbed calibrated log-strength is within gap of leader.
    Far-behind candidates cannot jump ahead in any stage.
    """
    n = scores.shape[1]
    if sigma == 0 or near_margin(scores, baseline) > gap:
        return np.broadcast_to(baseline,(count,5)).copy()
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal((count,n))*scale[None,:]*sigma
    available = np.ones((count,n), dtype=bool)
    result = np.empty((count,5), dtype=np.int32)
    ix = np.arange(count)
    for stage in range(5):
        original = np.where(available,scores[stage],-np.inf)
        best = original.max(axis=1)
        close = available & (original >= best[:,None]-gap)
        chosen = np.argmax(np.where(close,scores[stage]+noise,-np.inf),axis=1)
        result[:,stage] = chosen
        available[ix,chosen] = False
    return result


def consensus(draws,n):
    # Choose the actually simulated sequence maximizing total position frequencies.
    # This preserves distinct runners and every stage's near-tie restriction.
    counts = np.vstack([np.bincount(draws[:,j],minlength=n) for j in range(5)])
    total = counts[np.arange(5)[None,:],draws].sum(axis=1)
    return draws[int(np.argmax(total))].copy()


def metrics(draws,truth,baseline,n):
    decision = consensus(draws,n)
    out = {"p_any_order_change":float(np.any(draws!=baseline,axis=1).mean()),
           "p_top5_membership_change":float((~np.isin(draws,baseline).all(axis=1)).mean()),
           "consensus_changed":float(np.any(decision!=baseline))}
    for k in KS:
        actual = truth[:k]
        overlap = np.isin(draws[:,:k],actual).sum(axis=1)
        d = np.isin(decision[:k],actual).sum()
        b = np.isin(baseline[:k],actual).sum()
        out.update({
            f"top{k}_baseline_overlap":float(b),
            f"top{k}_random_expected_overlap":float(overlap.mean()),
            f"top{k}_consensus_overlap":float(d),
            f"top{k}_baseline_exact":float(b==k),
            f"top{k}_random_expected_exact":float((overlap==k).mean()),
            f"top{k}_consensus_exact":float(d==k),
            f"top{k}_baseline_ordered_exact":float(np.array_equal(baseline[:k],actual)),
            f"top{k}_random_expected_ordered_exact":float(np.all(draws[:,:k]==actual,axis=1).mean()),
            f"top{k}_consensus_ordered_exact":float(np.array_equal(decision[:k],actual)),
        })
    return out


def aggregate(rows):
    if not rows:
        return {"races":0}
    out = {"races":len(rows)}
    for k in rows[0][2]:
        out[k] = float(np.mean([x[2][k] for x in rows]))
    return out


def paired(rows, k, variant, repeats=1000):
    groups = defaultdict(list)
    for day, _, m in rows:
        week = date.fromisoformat(day).isocalendar()[:2]
        groups[week].append(m[f"top{k}_{variant}_overlap"]-m[f"top{k}_baseline_overlap"])
    totals = np.array([sum(v) for v in groups.values()])
    counts = np.array([len(v) for v in groups.values()])
    rng = np.random.default_rng(SEED)
    ix = rng.integers(0,len(counts),(repeats,len(counts)))
    sample = totals[ix].sum(axis=1)/counts[ix].sum(axis=1)
    return {"delta":float(totals.sum()/counts.sum()),
            "interval_95":np.quantile(sample,[.025,.975]).tolist(), "weeks":len(counts)}


def evaluate(prepared, kind, sigma, count):
    results = []
    for day, rid, scores, baseline, truth, scale in prepared:
        near = near_margin(scores,baseline) <= GAP
        sigma_scale = scale if kind=="individual" else np.ones(len(scale))
        draws = simulate(scores,baseline,sigma_scale,sigma,count if near else 1,race_seed(rid))
        results.append((day,near,metrics(draws,truth,baseline,len(scale))))
    near_rows = [r for r in results if r[1]]
    out = {"all":aggregate(results), "near":aggregate(near_rows)}
    if near_rows:
        out["paired_near"] = {
            v:{str(k):paired(near_rows,k,v) for k in KS}
            for v in ("random_expected","consensus")
        }
    return out


def objective(result):
    # Equal weight to normalized per-k overlap of simulated near-tie sequences.
    q = result["near"]
    return float(np.mean([q[f"top{k}_random_expected_overlap"]/k for k in KS]))


def main():
    if ROOT.exists():
        raise ValueError("Immutable report already exists")
    order, records, manifest = rebuild()
    lock, ranker = frozen_ranker(manifest)
    # H1 was used by Full50 calibration; H2 chooses experiment settings.
    targets = {"calibration":[r for r in order["validation"] if r["date"] >= "2025-07-01"],
               "evaluation":order["test"]}
    if max(r["date"] for r in targets["calibration"]) >= min(r["date"] for r in targets["evaluation"]):
        raise ValueError("Chronology violated")
    del order
    raw = read_raw(records)
    scalar_features(targets,raw)
    reg = prior_regularities(targets,raw)
    del raw
    gc.collect()
    truth = {r["race_id"]:finish(r["participants"]) for r in records}
    del records
    prepared = {}
    coverage = {}
    for split,rows in targets.items():
        rank_rows = add_truth(rows,truth)
        dataset = []
        scales = []
        counts = []
        for r in rank_rows:
            s,b = score_matrix(r,ranker)
            scale,n = reg[r["race_id"]]
            dataset.append((r["date"],r["race_id"],s,b,np.asarray(r["true_top5_index"]),scale))
            scales.extend(scale.tolist())
            counts.extend(n.tolist())
        prepared[split] = dataset
        coverage[split] = {"candidate_races":len(rows),"valid_top5_races":len(dataset),
                           "near_races":int(sum(near_margin(s,b)<=GAP for _,_,s,b,_,_ in dataset)),
                           "runner_history_coverage":float(np.mean(np.asarray(counts)>0)),
                           "runner_scale_quantiles":np.quantile(scales,[0,.25,.5,.75,1]).tolist()}
        if len(dataset)<300 or coverage[split]["near_races"]<100:
            raise ValueError("Insufficient valid near-tie data")
        print("PREPARED",split,coverage[split],flush=True)
    del targets,reg,truth
    gc.collect()
    calibration = {}
    selected = {}
    for kind in ("constant","individual"):
        candidates = []
        for sigma in SIGMAS:
            result = evaluate(prepared["calibration"],kind,sigma,CAL_DRAWS)
            obj = objective(result)
            candidates.append({"sigma":sigma,"selection_objective":obj,**result})
            print("CALIBRATION",kind,sigma,obj,flush=True)
        calibration[kind] = candidates
        # If equally good, prefer less noise. Zero retained as untouched baseline;
        # positive variants are evaluated even if no gain, to test the hypothesis.
        selected[kind] = max(candidates,key=lambda x:(x["selection_objective"],-x["sigma"]))["sigma"]
    protocol = {
        "status":"FROZEN_BEFORE_2026_EVALUATION","source_commit":SOURCE,
        "baseline_lock_sha256":sha(MODEL/"frozen.json"),"ranking_sha256":lock["model_hashes"]["ranking.json"],
        "input_sha256":{k:v["sha256"] for k,v in manifest["splits"].items()},
        "script_sha256":sha(Path(__file__)),
        "calibration":"2025-07..2025-12","evaluation":"2026-01..2026-09 (reused exploratory)",
        "gap_calibrated_log_strength":GAP,"sigma_grid":list(SIGMAS),"selected_sigmas":selected,
        "calibration_draws":CAL_DRAWS,"evaluation_draws":TEST_DRAWS,"seed":SEED,
        "objective":"Mean of normalized expected top3/4/5 overlap, close races only",
        "individual_scale":"Shrunk strictly prior-day variance of normalized finish percentiles; DQ=0; unknown missing; 10 pseudo-observations; clip .60..1.60",
        "scope":"Offline aggregate evaluation only; no model refit, no production changes",
    }
    save(ROOT/"protocol.json",protocol)
    results = {}
    for kind,sigma in selected.items():
        result = evaluate(prepared["evaluation"],kind,sigma,TEST_DRAWS)
        results[kind] = result
        print("EVALUATION",kind,sigma,json.dumps(result["near"]),flush=True)
    save(ROOT/"evaluation.json",{
        "status":"COMPLETED_EXPLORATORY_NOT_ACTIVATED","coverage":coverage,
        "protocol":protocol,"calibration":calibration,"evaluation":results,
        "limitations":[
            "Archived declarations may not be certified prestart. 2025-H2 and 2026 have been examined in earlier research.",
            "Simulated position frequencies are stability diagnostics, not calibrated true finish probabilities.",
            "Rank variance is a proxy for individual uncertainty, not a measured error distribution.",
            "Positive sigma tested even if deterministic baseline is superior; never choose using 2026.",
            "Intervals use paired week clusters; no adjustment for multiple experiments. No odds or live predictions.",
        ],
        "production_changed":False,"recommendations_allowed":False,
    })


def selftest():
    s = np.tile(np.array([2.,1.95,1.9,1.,.5,0.]),(5,1))
    b = np.array(greedy(strengths(s,np.ones(5)),5))
    d = simulate(s,b,np.ones(6),.12,10000,1)
    assert d.shape==(10000,5) and np.all(np.sort(d,axis=1)[:,1:]!=np.sort(d,axis=1)[:,:-1])
    assert np.all(d[:,0]<3) and np.any(d!=b)
    assert np.array_equal(d,simulate(s,b,np.ones(6),.12,10000,1))
    assert np.array_equal(simulate(s,b,np.ones(6),0,100,1),np.broadcast_to(b,(100,5)))
    assert prior_scale((0,0.,0.))==1.
    a=update(update((0,0.,0.),0.),1.)
    assert a==(2,.5,.5) and prior_scale(a)>1.
    m=metrics(d,b,b,6)
    assert m["top5_baseline_overlap"]==5 and 0<=m["p_any_order_change"]<=1
    print("Stochastic scope, determinism, unique ranks and prior variance tests passed",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--self-test",action="store_true")
    args=parser.parse_args()
    selftest() if args.self_test else main()
