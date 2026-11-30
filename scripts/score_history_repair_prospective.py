"""Independent forward-only scorecard for History Repair Shadow V1.1.

Read archived PRESTART sidecars as written. Never recompute model predictions
after knowing race outcomes, never substitute retrospectively generated replays.
"""
import json
import math
import random
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

from turf_lab.evidence import dump
from turf_lab.history_sync import History
from turf_lab.month_history import identity
# Deliberately stdlib-only: daily settlement must not depend on inference code.
CANDIDATE_VERSION = "history_repair_shadow_v1_1_nancy_alias"


def score(sidecar, finish):
    winner = finish[0]
    result = {}
    for version in ("v3_baseline", "research_candidate"):
        p = {int(n): float(v) for n, v in sidecar[version]["probabilities"].items()}
        order = sorted(p, key=lambda n: (-p[n], n))
        result[version] = {
            "winner_probability": p[winner],
            "log_loss": -math.log(max(1e-15, p[winner])),
            "brier": sum((v-int(n==winner))**2 for n,v in p.items()),
            "top1_correct": int(order[0]==winner),
            "top4_overlap": len(set(order[:4]) & set(finish[:4])),
            "top5_overlap": len(set(order[:5]) & set(finish[:5])),
            "top4_exact": int(set(order[:4]) == set(finish[:4])),
            "top5_exact": int(set(order[:5]) == set(finish[:5])),
        }
    return result


OUT = Path("reports/history_repair_shadow_v1/prospective_scores.json")
BEGIN = datetime.fromisoformat("2026-11-22T00:00:00+01:00")
MIN_RACES_FOR_REVIEW = 200
MIN_DAYS_FOR_INTERVALS = 10
METRICS = ("log_loss", "brier", "top1_correct", "top4_overlap",
           "top5_overlap", "top4_exact", "top5_exact")


def validate_sidecar(path):
    sidecar = json.loads(Path(path).read_text())
    if sidecar.get("status") != "PRESTART_HISTORY_REPAIR_SHADOW":
        raise ValueError("Not a real prestart sidecar")
    if sidecar.get("candidate") != CANDIDATE_VERSION:
        raise ValueError("Shadow model version mismatch")
    if sidecar.get("recommendations_allowed") is not False:
        raise ValueError("Not an isolated paper-only forecast")
    accepted_rules={"SCHEDULED_FIRST_TWO_FRENCH_HARNESS_WITH_40MIN_LEAD",
                    "SCHEDULED_FIRST_TEN_FRENCH_HARNESS_WITH_40MIN_LEAD_V2"}
    if (sidecar.get("is_independent_prospective_validation") is not True
            or sidecar.get("selection_rule") not in accepted_rules):
        raise ValueError("Not a predeclared deterministic cohort capture")
    if sidecar["selection_rule"]=="SCHEDULED_FIRST_TEN_FRENCH_HARNESS_WITH_40MIN_LEAD_V2":
        plan_path=Path(sidecar.get("daily_cohort_plan",""))
        if (not plan_path.as_posix().startswith(
                    "reports/history_repair_shadow_v1/prospective_forecasts/")
                or plan_path.name!="selection_plan.json"
                or plan_path.parent!=Path(path).parent.parent):
            raise ValueError("Missing same-day immutable ten-race selection plan")
        plan=json.loads(plan_path.read_text())
        scheduled=next((r for r in plan["selected"]
                        if r["race_id"]==sidecar["race_id"]),None)
        if (plan.get("selection_rule")!=sidecar["selection_rule"]
                or plan.get("daily_target")!=10
                or plan.get("date")!=sidecar["race_id"][:10]
                or len(plan["selected"])>10 or len({r["race_id"] for r in plan["selected"]})!=len(plan["selected"])
                or not scheduled
                or scheduled["selection_index"]!=sidecar.get("selection_index")
                or scheduled["start_ms"]!=int(datetime.fromisoformat(
                    sidecar["scheduled_start"]).timestamp()*1000)
                or datetime.fromisoformat(plan["created_at_utc"])>=datetime.fromisoformat(
                    sidecar["original_predicted_at"])):
            raise ValueError("Ten-race original prospective provenance does not match frozen plan")
    start = datetime.fromisoformat(sidecar["scheduled_start"])
    forecasted = datetime.fromisoformat(sidecar["shadow_calculated_at"])
    originally = datetime.fromisoformat(sidecar["original_predicted_at"])
    if any(s.tzinfo is None for s in (start, forecasted, originally)):
        raise ValueError("Naive timestamps forbidden")
    if forecasted < BEGIN or not (originally <= forecasted < start):
        raise ValueError("Shadow not in the independent prospective window")
    source = Path(sidecar["source_prediction"])
    if source.is_absolute() or source.parent != Path(path).parent:
        raise ValueError("Original forecast must be co-located with sidecar")
    frozen = json.loads(source.read_text())
    if frozen.get("race_id") != sidecar["race_id"] or frozen.get("status") != "PRESTART_RESEARCH":
        raise ValueError("Original forecast mismatch")
    if frozen.get("predicted_at") != sidecar["original_predicted_at"]:
        raise ValueError("Original prediction timestamp mismatch")
    if frozen.get("scheduled_start") != sidecar["scheduled_start"]:
        raise ValueError("Original scheduled start mismatch")
    active = frozen["models"]["available_history_v3"]
    if active["model_sha256"] != sidecar["frozen_v3_model_sha256"]:
        raise ValueError("Frozen V3 model mismatch")
    if sidecar["race_id"] != frozen["target_snapshot"]["race_id"]:
        raise ValueError("Target race mismatch")
    active_nums = {p["numPmu"] for p in frozen["target_snapshot"]["participants"]
                   if p["statut"] == "PARTANT"}
    all_nums = {p["numPmu"] for p in frozen["target_snapshot"]["participants"]}
    for key in ("v3_baseline", "research_candidate"):
        probs = {int(n): float(p) for n, p in sidecar[key]["probabilities"].items()}
        if set(probs) != all_nums or any(not math.isfinite(x) or x < 0 or x > 1 for x in probs.values()):
            raise ValueError("Invalid predicted probabilities")
        if abs(sum(probs.values()) - 1) > 1e-8 or any(probs[n] != 0 for n in all_nums-active_nums):
            raise ValueError("Probabilities not normalized over active field")
    base = {int(n):p for n,p in active["probabilities"].items()}
    prior = {int(n):p for n,p in sidecar["v3_baseline"]["probabilities"].items()}
    if any(abs(base[n]-prior[n]) > 1e-9 for n in all_nums):
        raise ValueError("Sidecar V3 baseline was changed")
    return sidecar, frozen


# Outcome-only reconciliation. Never modify frozen probabilities.
RECONCILIATION_POLICY = "same_race_final_programme_shift_v1"
MAX_SCHEDULE_SHIFT_MS = 30 * 60 * 1000
MIN_SHIFTED_PRESTART_LEAD_MS = 10 * 60 * 1000


def reconcile_start(record, prediction, latest_forecast_at=None):
    """Match revised official scheduled times, not an asserted actual start."""
    original = int(datetime.fromisoformat(prediction["scheduled_start"]).timestamp()*1000)
    official = int(record["scheduled_start_ms"])
    delta = official - original
    diag = {"policy": RECONCILIATION_POLICY, "original_start_ms": original,
            "official_start_ms": official, "shift_seconds": delta / 1000,
            "status": "EXACT" if not delta else "REJECTED"}
    if not delta:
        return True, diag
    def reject(reason):
        diag["reason"] = reason
        return False, diag
    if abs(delta) > MAX_SCHEDULE_SHIFT_MS:
        return reject("SHIFT_EXCEEDS_30_MINUTES")
    source = prediction["target_snapshot"]
    rid = prediction["race_id"]
    a, b, detail = source.get("course", {}), record.get("course", {}), record.get("detail", {})
    if not isinstance(detail, dict):
        return reject("MISSING_FINAL_DETAIL")
    if (source.get("race_id") != rid or record.get("race_id") != rid
            or source.get("date") != rid[:10] or record.get("date") != rid[:10]
            or source.get("scheduled_start_ms") != original
            or a.get("heureDepart") != original or b.get("heureDepart") != official
            or detail.get("heureDepart") != official
            or detail.get("arriveeDefinitive") is not True):
        return reject("MISSING_OR_CONFLICTING_SCHEDULE_EVIDENCE")
    for key in ("venue", "distance_m", "country", "start_type"):
        if source.get(key) is None or source.get(key) != record.get(key):
            return reject("RACE_METADATA_MISMATCH:" + key)
    for key in ("numReunion", "numOrdre", "libelle", "discipline", "distance"):
        if a.get(key) is None or a.get(key) != b.get(key):
            return reject("COURSE_METADATA_MISMATCH:" + key)
    if any(datetime.fromtimestamp(ms/1000, ZoneInfo("Europe/Paris")).date().isoformat()
           != rid[:10] for ms in (original, official)):
        return reject("SCHEDULE_DATE_MISMATCH")
    if not latest_forecast_at:
        return reject("MISSING_FINAL_FORECAST_TIMESTAMP")
    stamp = datetime.fromisoformat(latest_forecast_at)
    if stamp.tzinfo is None:
        return reject("NAIVE_FINAL_FORECAST_TIMESTAMP")
    lead = min(original, official) - int(stamp.timestamp()*1000)
    diag["lead_before_earliest_seconds"] = lead / 1000
    if lead < MIN_SHIFTED_PRESTART_LEAD_MS:
        return reject("INSUFFICIENT_LEAD_BEFORE_EARLIEST_SCHEDULE")
    diag["status"] = "SCHEDULE_SHIFT_VERIFIED"
    return True, diag


def verified_top5(history, prediction, latest_forecast_at=None, diagnostic=None):
    source = prediction["target_snapshot"]
    rid = prediction["race_id"]
    record = next((r for r in history["records"] if r["race_id"] == rid), None)
    if record is None:
        return None, "AWAITING_VERIFIED_RESULT"
    ok, timing = reconcile_start(record, prediction, latest_forecast_at)
    if diagnostic is not None:
        diagnostic.update(timing)
    if not ok:
        return None, "RACE_START_MISMATCH"
    old = {p["numPmu"]: p for p in source["participants"]}
    new = {p["numPmu"]: p for p in record["participants"]}
    if (len(old) != len(source["participants"]) or len(new) != len(record["participants"])
            or set(old) != set(new)):
        return None, "FIELD_MISMATCH"
    for n in old:
        if old[n]["statut"] != new[n]["statut"] or identity(old[n]) != identity(new[n]):
            return None, "HORSE_IDENTITY_OR_STARTER_MISMATCH"
    selected = {}
    for n, runner in new.items():
        rank = runner.get("ordreArrivee")
        if isinstance(rank, int) and 1 <= rank <= 5:
            if rank in selected:
                return None, "DUPLICATE_FINISH"
            selected[rank] = n
    if set(selected) != {1,2,3,4,5}:
        return None, "NO_UNIQUE_OFFICIAL_TOP5"
    return [selected[i] for i in range(1,6)], "VERIFIED_OFFICIAL"


def confidence_by_day(rows, metric, repeats=600):
    days = defaultdict(list)
    for r in rows:
        v = (r["metrics"]["research_candidate"][metric] -
             r["metrics"]["v3_baseline"][metric])
        days[r["race_id"][:10]].append(v)
    if len(days) < MIN_DAYS_FOR_INTERVALS:
        return None
    rng = random.Random(20261122)
    keys = sorted(days)
    samples = []
    for _ in range(repeats):
        sample = [x for _ in keys for x in days[rng.choice(keys)]]
        samples.append(mean(sample))
    samples.sort()
    return [samples[int(repeats*.025)], samples[int(repeats*.975)-1]]


def run(source_paths=None, dest=OUT):
    if source_paths is None:
        # Validation must NOT mix user-selected races with the deterministic
        # scheduled sample. On-demand captures remain separately archived.
        source_paths = sorted(
            Path("reports/history_repair_shadow_v1/prospective_forecasts").glob(
                "*/*/history_repair_shadow_v1_1.json")
        )
    accepted = defaultdict(list)
    exclusions = []
    for p in source_paths:
        try:
            s, forecast = validate_sidecar(p)
            accepted[s["race_id"]].append((s["shadow_calculated_at"], str(p), s, forecast))
        except (OSError, ValueError, KeyError, TypeError) as e:
            exclusions.append({"file": str(p), "reason": str(e)})
    chosen = [sorted(v, key=lambda row: row[0])[0] for v in accepted.values()]
    cache = {}
    history = History()
    scored, pending = [], []
    for _, filename, sidecar, frozen in sorted(chosen):
        day = sidecar["race_id"][:10]
        if day not in cache:
            try:
                cache[day] = history.day(day)
            except (KeyError, TypeError, OSError, ValueError) as e:
                cache[day] = {"records": [], "error": str(e)}
        timing = {}
        result, status = verified_top5(cache[day], frozen, sidecar["shadow_calculated_at"], timing)
        rec = {"race_id": sidecar["race_id"], "sidecar": filename,
               "model": CANDIDATE_VERSION, "status": status,
               "runner_changes": sidecar["runners_changed_recent5"],
               "start_reconciliation": timing}
        if result is None:
            pending.append(rec)
        else:
            rec.update({"finish_top5": result, "metrics": score(sidecar, result)})
            scored.append(rec)
    averages = {version:{m:mean(x["metrics"][version][m] for x in scored)
                  for m in METRICS} for version in ("v3_baseline","research_candidate")} if scored else {}
    differences = {m:{"candidate_minus_v3":mean(
       x["metrics"]["research_candidate"][m]-x["metrics"]["v3_baseline"][m] for x in scored),
       "clustered_95pct_ci":confidence_by_day(scored, m)} for m in METRICS} if scored else {}
    report = {"status":"PROSPECTIVE_SCORECARD",
              "version":CANDIDATE_VERSION, "recommendations_allowed":False,
              "prospective_start":"2026-11-22T00:00:00+01:00",
              "selection_cohort":"Deterministic predeclared first ten races per day, original two-race cohorts kept only for backward compatibility; no user-selected forecasts",
              "eligible_forecasts":len(chosen), "verified_results":len(scored),
              "schedule_shift_verified_results":sum(x["start_reconciliation"].get("status")=="SCHEDULE_SHIFT_VERIFIED" for x in scored),
              "start_reconciliation_policy":RECONCILIATION_POLICY,
              "pending_or_excluded_outcomes":len(pending),
              "candidate_changes":sum(x["runner_changes"]>0 for x in scored+pending),
              "validation_minimum_races":MIN_RACES_FOR_REVIEW,
              "validation_ready":len(scored)>=MIN_RACES_FOR_REVIEW,
              "means":averages, "paired_differences":differences,
              "scored":scored, "awaiting_outcomes":pending,
              "invalid_forecasts":exclusions,
              "limitations":[
                "Only predeclared scheduled cohort sidecars and independent verified race outcomes; no on-demand cherry-picking.",
                "This is a paired sample; formal promotion requires new independent test and reviewed gate.",
                "No historical PMU prices reused as executable bets; no ROI or automatic bets.",
                "Never replace the frozen original prediction with a retrospective replay."
              ]}
    dump(dest, report)
    return report


if __name__ == "__main__":
    import pprint
    report = run()
    pprint.pp({k:report[k] for k in (
        "eligible_forecasts","verified_results","pending_or_excluded_outcomes",
        "validation_ready","means","paired_differences")})
