"""Read-only forensic audit of prospective outcomes rejected by the strict scorer."""
from collections import defaultdict, Counter
from pathlib import Path
from scripts.analyze_v4_errors import SOURCE, OUT, read
from scripts.score_history_repair_prospective import verified_top5
from turf_lab.history_sync import History
from turf_lab.month_history import identity
from turf_lab.evidence import dump

def audit():
    history=History(); cache={}; rows=[]
    for item in read(SOURCE)["pending"]:
        rid=item["race_id"]; day=rid[:10]; folder=Path(item["source"]).parent
        try:
            if day not in cache:cache[day]=history.day(day)
            original=read(folder/"prediction.json");saved=read(item["source"])
            record=next((x for x in cache[day]["records"] if x["race_id"]==rid),None)
            timing={}
            order,status=verified_top5(cache[day],original,saved["generated_at"],timing)
            row={"race_id":rid,"reported_status":item["outcome"],"current_status":status,"timing":timing}
            if record is not None:
                old={p["numPmu"]:p for p in original["target_snapshot"]["participants"]}
                new={p["numPmu"]:p for p in record["participants"]}
                changes=[]; ranks=defaultdict(list)
                for n in sorted(set(old)|set(new)):
                    a,b=old.get(n),new.get(n)
                    if a is None or b is None:
                        changes.append({"number":n,"type":"FIELD_CHANGE"});continue
                    try: same=identity(a)==identity(b)
                    except ValueError:same=False
                    if not same or a.get("statut")!=b.get("statut"):
                        changes.append({"number":n,"name_before":a.get("nom"),"name_after":b.get("nom"),
                           "identity_matches":same,"status_before":a.get("statut"),"status_after":b.get("statut"),
                           "id_before":a.get("idCheval"),"id_after":b.get("idCheval"),
                           "mother_before":a.get("nomMere"),"mother_after":b.get("nomMere"),
                           "father_before":a.get("nomPere"),"father_after":b.get("nomPere")})
                    rank=b.get("ordreArrivee")
                    if isinstance(rank,int) and not isinstance(rank,bool) and 1<=rank<=5:
                        ranks[rank].append({"number":n,"name":b.get("nom"),"status":b.get("statut"),"incident":b.get("incident")})
                duplicate={str(k):v for k,v in ranks.items() if len(v)>1}
                row.update(changes=changes,duplicate_positions=duplicate,
                           official_top5_slots={str(k):v for k,v in ranks.items()},
                           disposition="KEEP_EXCLUDED_UNDER_FROZEN_PROTOCOL" if order is None else "ELIGIBLE_ON_NEXT_OFFICIAL_SCORING",
                           explanation="FIELD_OR_STATUS_CHANGE" if changes else "AMBIGUOUS_FINISH" if duplicate else status)
            else:row["disposition"]="WAIT_FOR_VERIFIED_OFFICIAL_RESULT"
            rows.append(row)
        except Exception as e:rows.append({"race_id":rid,"audit_error":repr(e),"disposition":"KEEP_EXCLUDED"})
    result={"research_only":True,"model_modified":False,"protocol_modified":False,
            "races":len(rows),"status_counts":dict(Counter(r.get("current_status","AUDIT_ERROR") for r in rows)),
            "rows":rows}
    dump(OUT/"pending_forensics.json",result)
    print(result,flush=True)

if __name__=="__main__":audit()
