"""Read-only coverage audit of the frozen scientific cohort plans and their source programmes."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections import Counter
from turf_lab.evidence import EvidenceStore, races, reunions, dump
from scripts.analyze_v4_errors import OUT, SOURCE, read

ROOT=Path("reports/history_repair_shadow_v1/prospective_forecasts")

def run():
    report=read(SOURCE); rows=[]
    for planfile in sorted(ROOT.glob("*/selection_plan.json")):
        folder=planfile.parent;plan=read(planfile);day=plan["date"]
        row={"date":day,"created_at_utc":plan["created_at_utc"],"selected":len(plan["selected"])}
        try:
            programme=EvidenceStore(folder/"discovery",max_requests=0).programme(day)
            if programme is None:raise ValueError("Archived programme unavailable")
            candidates=list(races(programme))
            cutoff=datetime.fromisoformat(plan["created_at_utc"])+timedelta(minutes=plan["lead_minutes"])
            upcoming=sorted(((m,c) for m,c in candidates if datetime.fromtimestamp(c["heureDepart"]/1000,timezone.utc)>=cutoff),
                          key=lambda mc:(mc[1]["heureDepart"],mc[0]["numOfficiel"],mc[1]["numOrdre"]))
            expected=[f"{day}_R{m['numOfficiel']}C{c['numOrdre']}" for m,c in upcoming[:plan["daily_target"]]]
            observed=[p["race_id"] for p in plan["selected"]]
            daily=read(folder/"daily_summary.json") if (folder/"daily_summary.json").exists() else {}
            row.update(programme_french_harness=len(candidates),eligible_at_plan=len(upcoming),
                       ineligible_due_to_lead=len(candidates)-len(upcoming),plan_matches_rule=expected==observed,
                       captured=daily.get("v4_prestart_captured"),failed_or_late=daily.get("failed_or_late"),
                       shortfall_reason=("PLAN_MISMATCH" if expected!=observed else
                         "INSUFFICIENT_SOURCE_RACES" if len(candidates)<plan["daily_target"] else
                         "LATE_PLAN_CREATION" if len(upcoming)<plan["daily_target"] else "NONE"))
        except Exception as e:row["audit_error"]=repr(e)
        rows.append(row)
    result={"read_only":True,"protocol_modified":False,"verified":report["verified_results"],
            "captures":report["original_captures"],"days":rows,
            "reason_counts":dict(Counter(r.get("shortfall_reason","AUDIT_ERROR") for r in rows)),
            "limitations":["Only originally archived programme; no retrospective selections.",
                           "Source race count is not a guarantee of real-world full programme.",
                           "A delayed trigger cannot be repaired by fabricating previous captures."]}
    dump(OUT/"cohort_plan_audit.json",result)
    print(result,flush=True)

if __name__=="__main__":run()
