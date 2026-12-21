"""Export one daily run's archived research results; never reuse an older request."""
import argparse
import json
import math
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def stamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Missing timezone")
    return dt


def archived_before(path, start):
    value = subprocess.check_output(
        ["git", "log", "-1", "--format=%cI", "--", str(path)], text=True
    ).strip()
    return bool(value) and stamp(value) < stamp(start)


def probabilities(mapping, field, active):
    values = {int(k): float(v) for k, v in mapping.items()}
    if not active <= values.keys() <= field or any(
        not math.isfinite(v) or not 0 <= v <= 1 for v in values.values()
    ) or not math.isclose(sum(values.values()), 1, abs_tol=1e-8, rel_tol=0) or any(
        values.get(n, 0) != 0 for n in field - active
    ):
        raise ValueError("Invalid probability field")
    return values


def ordered_top5(numbers, stage):
    """Most probable exact five-position sequence under archived stage scores.

    Keep the maximum path per removed subset: subsequent conditional choices
    depend only on the remaining field and the position, not past ordering.
    This is derived research output, not a change to the frozen unordered Top5.
    """
    from scripts.operational_topk import weights
    nums = tuple(int(n) for n in numbers)
    n = len(nums)
    w = weights(stage)
    if n < 5 or len(set(nums)) != n or len(w[0]) != n:
        raise ValueError("Invalid ordered Top5 field")
    states = {0: (1.0, ())}
    for t in range(5):
        nxt = {}
        for mask, (mass, order) in states.items():
            remaining = [j for j in range(n) if not mask & (1 << j)]
            denom = sum(w[t][j] for j in remaining)
            for j in remaining:
                key = mask | (1 << j)
                candidate = (mass * w[t][j] / denom, order + (nums[j],))
                previous = nxt.get(key)
                if previous is None or (-candidate[0], candidate[1]) < (-previous[0], previous[1]):
                    nxt[key] = candidate
        states = nxt
    mass, order = min(states.values(), key=lambda x: (-x[0], x[1]))
    return order, mass


def result(row, day, run_id, attempt, archive_check=archived_before):
    import hashlib
    race=row["race"];rid=day+"_"+race;request=f"batch-{run_id}-{attempt}-{race}"
    path=Path("reports/daily_full50")/day/race/request/"status.json"
    out=dict(v3="MISSING",v4="MISSING",full50="MISSING",rows=[],topk=[],error="",source=str(path),
             v3_time=None,v4_time=None,full50_time=None,history=None,model_v3=None)
    try:
        s=read(path);start=s["scheduled_start"]
        if (s["race_id"]!=rid or s["request_id"]!=request or s["status"]!="PRESTART_RESEARCH_OUTSIDE_COHORT" or
            s["recommendations_allowed"] is not False or not stamp(s["generated_at"])<stamp(start) or
            not archive_check(path,start) or not archive_check(path,row["scheduled_start"])):
            raise ValueError("Wrong or late daily archive")
        src=Path(s["source"])
        expected_files={"prediction.json","history_repair_shadow_v1_1.json","v4_speed_context.json","v4_aux_context.json","v4_integrated.json"}
        if set(s["source_hashes"])!=expected_files:raise ValueError("Missing source evidence")
        for f,d in s["source_hashes"].items():
            file=src.parent/f
            if hashlib.sha256(file.read_bytes()).hexdigest()!=d or not archive_check(file,start):raise ValueError("Changed or late source: "+f)
        original=read(src.parent/"prediction.json");v4=read(src)
        if original["race_id"]!=rid or v4["race_id"]!=rid or original["history_sha256"]!=s["history_sha256"]:raise ValueError("Source mismatch")
        if set(s["models"])!={"V3","V4","FULL50"}:raise ValueError("Unexpected models")
        participants=original["target_snapshot"]["participants"]
        field={p["numPmu"] for p in participants};active={p["numPmu"] for p in participants if p["statut"]=="PARTANT"}
        p3,p4,p50=(probabilities(s["models"][m],field,active) for m in ("V3","V4","FULL50"))
        m=original["models"]["available_history_v3"]
        if s.get("release"):
            from scripts.daily_release import calculate,RELEASE,ROOT
            if s["release"]!=RELEASE or s["model_hashes"]!=read(ROOT/"complete.json")["hashes"]:
                raise ValueError("Unexpected model release")
            check,_,new,_=calculate(src,s["extras"])
            from scripts.daily_dashboard import dashboard
            from scripts.score_v4_integrated_prospective import assert_reproduced
            assert_reproduced(s["dashboard"],dashboard(new),"daily_dashboard")
            for key,actual in zip(("V3","V4","FULL50"),(p3,p4,p50)):
                if any(abs(actual[n]-check[key][n])>1e-10 for n in active):raise ValueError("Daily model mismatch")
            m={"model_sha256":s["model_hashes"]["equal_distance/v3/winner.json"]}
        else:
            check3=probabilities(m["probabilities"],field,active)
            check4=probabilities({r["number"]:r["probability"] for r in v4["winner_ranking"]},field,active)
            if any(abs(p3[n]-check3[n])>1e-10 or abs(p4[n]-check4[n])>1e-10 for n in active):raise ValueError("Baseline probability mismatch")
        if set(s["topk"])!={"V4","FULL50"}:raise ValueError("Incomplete TopK")
        tops=[]
        for model,ks in s["topk"].items():
            if set(ks)!={"top3","top4","top5","Top 5 ordre"}:raise ValueError("Incomplete ranking")
            for k,v in ks.items():
                nums=v["numbers"];mass=v["joint_probability"];size=3 if k=="top3" else 4 if k=="top4" else 5
                if len(nums)!=size or len(set(nums))!=size or not set(nums)<=active or not 0<mass<=1:raise ValueError("Invalid joint probability")
                tops.append((model,k,(" - " if k=="Top 5 ordre" else ", ").join(map(str,nums)),mass))
        out.update(v3="VERIFIED",v4="VERIFIED",full50="VERIFIED",v3_time=original["predicted_at"],
                   v4_time=v4["generated_at"],full50_time=s["generated_at"],topk=tops,
                   history=original.get("history_coverage",{}).get("last_collected_day"),model_v3=m.get("model_sha256"))
        for p in participants:
            n=p["numPmu"];out["rows"].append([n,p.get("nom"),p["statut"],p3.get(n),p4.get(n),p50.get(n)])
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError) as err:
        out["error"]=str(err)
    return out


def workbook(day, run_id, attempt, history_result, route_result, plan_result, inference_result, plan_path, output,
             result_reader=result):
    wb = Workbook()
    summary = wb.active
    summary.title = "Synthese"
    races = wb.create_sheet("Courses")
    detail = wb.create_sheet("Probabilites")
    top = wb.create_sheet("TopK recherche")
    skipped = wb.create_sheet("Exclusions")
    races.append(["Course", "Hippodrome", "Depart UTC", "V3", "V4", "FULL50", "Detail anomalie",
                  "V3 calcule UTC", "V4 calcule UTC", "FULL50 calcule UTC", "Historique jusqu'au", "SHA V3", "Source"])
    detail.append(["Course", "Hippodrome", "Numero", "Nom", "Statut", "P V3", "P V4", "P FULL50"])
    top.append(["Course", "Modele", "Top K", "Numeros", "Probabilite conjointe"])
    skipped.append(["Course", "Hippodrome", "Depart UTC", "Motif"])
    plan = None
    if plan_result == "success":
        try:
            plan = read(plan_path)
        except (OSError, ValueError):
            pass
    verified = 0
    selected = 0
    if plan is not None:
        for row in plan["include"]:
            selected += 1
            r = result_reader(row, day, run_id, attempt)
            verified += int(all(r[m] == "VERIFIED" for m in ("v3","v4","full50")))
            races.append([row["race"], row.get("venue"), row["scheduled_start"], r["v3"], r["v4"], r["full50"],
                          r["error"], r["v3_time"], r["v4_time"], r["full50_time"], r["history"], r["model_v3"], r["source"]])
            for values in r["rows"]:
                detail.append([row["race"], row.get("venue"), *values])
            for values in r["topk"]:
                top.append([row["race"], *values])
        for row in plan["skipped"]:
            skipped.append([row["race"], row.get("venue"), row["scheduled_start"], row["reason"]])
    complete = (history_result == "success" and route_result == "success"
                and plan_result == "success" and plan is not None and
                ((selected == 0 and inference_result == "skipped") or
                 (selected == verified and inference_result == "success")))
    overall = ("NO_ELIGIBLE" if selected == 0 else "COMPLETE") if complete else "INCOMPLETE"
    for row in [
        ["Indicateur", "Valeur"], ["Date (Paris)", day], ["Run GitHub", run_id], ["Tentative", attempt],
        ["Etat global", overall], ["Historique", history_result], ["Route", route_result],
        ["Planification", plan_result], ["Calculs", inference_result], ["Courses prevues", selected if plan else None],
        ["Courses V3/V4/FULL50 verifiees", verified], ["Exclusions", len(plan["skipped"]) if plan else None],
        ["Genere UTC", datetime.now(timezone.utc).isoformat()],
        ["Périmètre", "France, trot attelé, avant départ ; recherche uniquement"],
        ["Avertissement", "Une cellule vide signifie indisponible. Aucune valeur estimée ni résultat d'une ancienne demande."],
        ["Top K", "Top 3/4/5 sans ordre archivés V4/FULL50 (candidat expérimental) ; Top 5 ordre = séquence exacte de probabilité maximale issue des mêmes scores par position ; recherche uniquement."],
    ]:
        summary.append(row)
    for ws in wb:
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="17365D")
        for col in ws.columns:
            letter = get_column_letter(col[0].column)
            ws.column_dimensions[letter].width = min(75, max(12, max(len(str(c.value or "")) for c in col)+2))
        # Treat externally supplied names/diagnostics as text, never Excel formulas.
        for cellrow in ws.iter_rows(min_row=2):
            for c in cellrow:
                if isinstance(c.value, str):
                    c.data_type = "s"
    for row in detail.iter_rows(min_row=2, min_col=6, max_col=8):
        for c in row:
            c.number_format = "0.00%"
    for c in top["E"][1:]:
        c.number_format = "0.0000%"
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)
    actual = load_workbook(output, read_only=True)
    assert actual["Synthese"]["B5"].value == overall
    actual.close()
    return overall


class Regression(unittest.TestCase):
    def test_incomplete_and_empty(self):
        with tempfile.TemporaryDirectory() as d:
            p, x = Path(d)/"plan.json", Path(d)/"test.xlsx"
            self.assertEqual(workbook("2026-12-12","1","1","failure","skipped","skipped","skipped",p,x), "INCOMPLETE")
            p.write_text(json.dumps({"include": [], "skipped": []}))
            self.assertEqual(workbook("2026-12-12","1","1","success","success","success","skipped",p,x), "NO_ELIGIBLE")
    def test_missing_race(self):
        with tempfile.TemporaryDirectory() as d:
            p, x = Path(d)/"plan.json", Path(d)/"test.xlsx"
            p.write_text(json.dumps({"include":[{"race":"R1C1","scheduled_start":"2099-01-01T10:00:00Z"}],"skipped":[]}))
            self.assertEqual(workbook("2099-01-01","1","1","success","success","success","failure",p,x), "INCOMPLETE")
    def test_ordered_export(self):
        with tempfile.TemporaryDirectory() as d:
            p, x = Path(d)/"plan.json", Path(d)/"test.xlsx"
            p.write_text(json.dumps({"include":[{"race":"R1C1","scheduled_start":"2099-01-01T10:00:00Z"}],"skipped":[]}))
            def fixture(*args):
                return dict(v3="VERIFIED", v4="VERIFIED", full50="VERIFIED", rows=[],
                            topk=[("V4","top5","1, 2, 3, 4, 5",.1),
                                  ("V4","Top 5 ordre","5 - 3 - 1 - 4 - 2",.002)],
                            error="",source="test",v3_time=None,v4_time=None,full50_time=None,history=None,model_v3=None)
            self.assertEqual(workbook("2099-01-01","1","1","success","success","success","success",p,x,fixture), "COMPLETE")
            wb = load_workbook(x, read_only=True)
            rows = list(wb["TopK recherche"].values)
            self.assertEqual(rows[1], ("R1C1","V4","top5","1, 2, 3, 4, 5",.1))
            self.assertEqual(rows[2], ("R1C1","V4","Top 5 ordre","5 - 3 - 1 - 4 - 2",.002))
            wb.close()

    def test_ordered_top5(self):
        import itertools
        from scripts.operational_topk import weights
        nums = [17, 2, 9, 5, 3, 10]
        stage = [[2,1,-1,0,3,4],[1,4,0,3,-2,2],[0,3,4,2,1,-2],[3,1,2,0,4,-1],[0,1,3,2,-1,4]]
        w = weights(stage)
        def probability(order):
            remaining = list(range(len(nums)))
            mass = 1.0
            for t, j in enumerate(order):
                mass *= w[t][j] / sum(w[t][i] for i in remaining)
                remaining.remove(j)
            return mass
        expected = min(itertools.permutations(range(len(nums)), 5),
                       key=lambda order: (-probability(order), tuple(nums[j] for j in order)))
        actual, mass = ordered_top5(nums, stage)
        self.assertEqual(actual, tuple(nums[j] for j in expected))
        self.assertAlmostEqual(mass, probability(expected), places=14)
        self.assertEqual(ordered_top5(nums, [[0]*6]*5)[0], tuple(sorted(nums)[:5]))

    def test_probability_validation(self):
        self.assertEqual(probabilities({"1":.4,"2":.6,"3":0},{1,2,3},{1,2}),{1:.4,2:.6,3:0})
        with self.assertRaises(ValueError):
            probabilities({"1":.4,"2":.5,"3":.1},{1,2,3},{1,2})


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--date")
    p.add_argument("--plan", default="daily-plan/batch-plan.json")
    p.add_argument("--output")
    a = p.parse_args()
    if a.self_test:
        unittest.main(argv=["daily_excel"], exit=True)
    status = workbook(a.date, os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"],
                      os.environ["HISTORY_RESULT"], os.environ["ROUTE_RESULT"], os.environ["PLAN_RESULT"],
                      os.environ["INFERENCE_RESULT"], a.plan, a.output)
    print("Excel status:", status)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("status=" + status, file=out)


if __name__ == "__main__":
    main()



# Manual daily run requested 2026-12-15 (no functional change).
