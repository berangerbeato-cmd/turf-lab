"""Recalculate the archived 21 December inputs, without retroactive prestart claims."""
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo
import json,shutil
from scripts.daily_full50 import compute,history_for,stamp,read,sha
from scripts.daily_grid import render,display,KEYS,load_workbook
from scripts.daily_preparation_plan import distance_exclusion
from scripts.daily_release import calculate,RELEASE
from scripts.daily_dashboard import dashboard

def main():
    day="2026-12-21"
    paths=sorted((Path("reports/daily_full50")/day).glob("*/batch-50786523384-1-*/status.json"))
    assert len(paths)==13,len(paths)
    hashes,stats=history_for(date.fromisoformat(day))
    rows=[];skipped={};audit={}
    for path in paths:
        s=read(path)
        src=Path(s["source"])
        for f,d in s["source_hashes"].items():
            assert sha(src.parent/f)==d
        pred=read(src.parent/"prediction.json")
        t=pred["target_snapshot"]
        start=stamp(s["scheduled_start"])
        assert pred["race_id"]==s["race_id"]==t["race_id"] and t["date"]==day
        assert stamp(pred["predicted_at"])<=stamp(s["generated_at"])<start
        assert s["history_sha256"]==pred["history_sha256"] and pred["history_sha256"] in hashes
        race=path.parent.parent.name
        reason=distance_exclusion(t["course"],t["participants"])
        if reason:
            skipped[race]=reason
            continue
        result=compute(src,stats)
        check,_,new,_=calculate(src,result["extras"])
        grid=result["dashboard"]
        assert check==result["models"] and dashboard(new)==grid
        active={p["numPmu"] for p in t["participants"] if p["statut"]=="PARTANT"}
        assert all(set(grid[k]["numbers"])<=active for k in KEYS)
        rows.append((start.astimezone(ZoneInfo("Europe/Paris")).time(),race,t["venue"],len(active),grid))
        audit[race]=dict(source=str(path),**result)
        print(race,grid["confidence"])
    assert set(skipped)=={"R3C3","R3C5","R3C6","R3C8","R4C2"} and len(audit)==8
    out=Path("reports/daily_excel")/day/"Synthese_2026-12-21_sans_recul.xlsx"
    render(day,sorted(rows),"COMPLETE",out,replay=True)
    sheet=load_workbook(out).active
    for i,(_,race,venue,count,data) in enumerate(sorted(rows),5):
        assert [sheet.cell(i,j).value for j in range(2,11)]==[race,venue,count]+display(data)
        assert "●" in sheet.cell(i,5).number_format
    out.with_suffix(".json").write_text(json.dumps(dict(day=day,status="RETROSPECTIVE_RECALCULATION",release=RELEASE,
        excluded=skipped,results=audit),ensure_ascii=False,indent=2))
    print("Verified",out,sha(out),skipped)
if __name__=="__main__":main()
