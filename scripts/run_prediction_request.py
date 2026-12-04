"""Run explicit inputs or the versioned ChatGPT request; never silently use V1."""
import json,os
from datetime import datetime,timezone
from pathlib import Path
from turf_lab.evidence import dump


def record_history_repair_shadow(prediction_path, state):
    """Best-effort experimental forecast; never block or replace frozen V3."""
    try:
        from turf_lab.history_repair_shadow import replay
        report = replay(prediction_path)
        completed = datetime.now(timezone.utc)
        start = datetime.fromisoformat(report['scheduled_start'])
        if completed >= start:
            state['history_repair_shadow_status'] = 'LATE_NOT_ARCHIVED'
            state['history_repair_shadow_reason'] = 'Replay ended after start; not a prospective observation'
            return
        report['status'] = 'PRESTART_HISTORY_REPAIR_SHADOW'
        report['shadow_calculated_at'] = completed.isoformat()
        report['source_request_id'] = state['request_id']
        report['is_independent_prospective_validation'] = False
        report['research_only'] = True
        report['recommendations_allowed'] = False
        dump(prediction_path.parent / 'history_repair_shadow_v1_1.json', report)
        state['history_repair_shadow_status'] = 'PRESTART_RECORDED'
    except Exception as error:
        # The production frozen models and odds comparison remain usable.
        state['history_repair_shadow_status'] = 'UNAVAILABLE'
        state['history_repair_shadow_reason'] = type(error).__name__ + ': ' + str(error)


def same_live_inputs(old,fresh):
    """Reuse only when race, active field and model-relevant attributes match."""
    from turf_lab.month_history import identity
    def key(p):
        return (p['numPmu'],identity(p),p['statut'],p.get('driver'),p.get('entraineur'),
                p.get('deferre'),p.get('age'),p.get('sexe'),p.get('handicapDistance'),
                p.get('musique'),p.get('gainsParticipant'),p.get('placeCorde'),
                p.get('indicateurInedit'),p.get('nombreCourses'),p.get('nombreVictoires'))
    return (all(old.get(k)==fresh.get(k) for k in ('race_id','venue','start_type','distance_m','scheduled_start_ms'))
            and old.get('course',{}).get('conditions')==fresh.get('course',{}).get('conditions')
            and sorted(map(key,old['participants']))==sorted(map(key,fresh['participants'])))


def resolve_quote_race(data, values, evidence_root):
    """Match the actual active field before expensive history scans.
    Operator meeting identifiers are not necessarily PMU identifiers.
    Never infer a partial match or modify the observation timestamp.
    """
    from turf_lab.evidence import EvidenceStore, races
    from turf_lab.operational_quotes import name, stamp
    from scripts.shadow_connections import live_record
    board = data.get('quotes')
    if not board:
        return values, None
    day, rn, cn = values[0], int(values[1]), int(values[2])
    if board.get('verified') is not True or not board.get('source_evidence'):
        raise ValueError('Unverified quote field')
    if board.get('race_id') != f'{day}_R{rn}C{cn}':
        raise ValueError('Requested race and screenshot race ID differ')
    rows = board['quotes']
    expected = {q['number']: name(q['name']) for q in rows}
    if len(expected) != len(rows) or len(expected) < 2:
        raise ValueError('Invalid or duplicate quote field')
    now = datetime.now(timezone.utc)
    observed = stamp(board['observed_at'])
    if observed > now:
        raise ValueError('Future quote timestamp')
    store = EvidenceStore(evidence_root, max_requests=31, delay=0)
    programme = store.programme(day)
    if not programme:
        raise ValueError('No verified programme for race mapping')
    candidates = [(m,c) for m,c in races(programme) if c['numOrdre']==cn
                  and datetime.fromtimestamp(c['heureDepart']/1000,timezone.utc)>now
                  and 0 < (datetime.fromtimestamp(c['heureDepart']/1000,timezone.utc)-observed).total_seconds()]  # Identity matching is independent of quote freshness; downstream gates remain unchanged.
    candidates.sort(key=lambda mc: mc[0]['numOfficiel'] != rn)
    matches = []
    for m,c in candidates:
        mr = m['numOfficiel']
        raw = store.race(day,mr,cn,'participants')
        if not raw:
            continue
        try:
            target = live_record(day,m,c,raw.get('participants'),datetime.now(timezone.utc))
        except ValueError:
            continue
        actual = {p['numPmu']:name(p['nom']) for p in target['participants'] if p['statut']=='PARTANT'}
        if actual == expected:
            matches.append((mr,target))
            if mr == rn:
                break  # exact complete field confirms the requested identifier
    if len(matches) != 1:
        raise ValueError('No unique verified PMU race matching all screenshot runners')
    mr,target = matches[0]
    original = board['race_id']
    board['race_id'] = target['race_id']
    return [day,str(mr),str(cn)], {'operator_race_id':original,'pmu_race_id':target['race_id'],
        'venue':target['venue'],'matched_active_runners':len(expected),
        'observed_at':board['observed_at']}


def main():
    values=[os.environ.get(k,'') for k in ('RACE_DATE','RACE_MEETING','RACE_NUMBER')]
    if any(values) and not all(values):raise ValueError('All three explicit inputs required')
    explicit=any(values)
    data=json.loads(Path(os.environ.get('RACE_REQUEST_FILE','config/prediction_request.json')).read_text()) if not explicit else {}
    if not explicit:values=[str(data[k]) for k in ('date','reunion','course')]
    state={'request_id':data.get('request_id',os.getenv('GITHUB_RUN_ID','explicit-local')),
           'race_id':f'{values[0]}_R{int(values[1])}C{int(values[2])}',
           'started_at':datetime.now(timezone.utc).isoformat(),'status':'RUNNING',
           'github_run_id':os.getenv('GITHUB_RUN_ID')}
    dump('reports/operational/request_status.json',state)
    dump('reports/v4/latest.json',{'version':'turf_lab_v4_fully_integrated_1',
        'race_id':state['race_id'],'request_id':state['request_id'],'status':'RUNNING',
        'decision':None,'recommendations_allowed':False})
    try:
        evidence_root=Path('predictions_operational')/values[0]/('mapping_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))/'evidence'
        values,mapping=resolve_quote_race(data,values,evidence_root)
        if mapping:
            state['race_mapping']=mapping
            state['race_id']=mapping['pmu_race_id']
            dump('reports/operational/request_status.json',state)
    except Exception as error:
        state.update(status='FAILED',error=str(error),completed_at=datetime.now(timezone.utc).isoformat())
        dump('reports/operational/request_status.json',state)
        dump('reports/v4/latest.json',{'version':'turf_lab_v4_fully_integrated_1','race_id':state['race_id'],
            'request_id':state['request_id'],'status':'BLOCKED_RACE_IDENTITY','decision':None,
            'recommendations_allowed':False,'reason':str(error)})
        raise
    try:
        # Use already calculated V4 inputs if the exact race and live runner
        # attributes still match. Write a new report, never rewrite the cohort.
        from turf_lab.evidence import EvidenceStore, races
        from scripts.shadow_connections import live_record
        from turf_lab.month_history import identity
        day,rn,cn=values[0],int(values[1]),int(values[2])
        root=Path('predictions_operational')/day
        cohort=Path('reports/history_repair_shadow_v1/prospective_forecasts')/day/f'R{rn}C{cn}'/'prediction.json'
        warm=Path('reports/v4_warm')/day/f'R{rn}C{cn}'/'prediction.json'
        candidates=[warm,cohort]+sorted(root.glob(state['race_id']+'_*/prediction.json'),reverse=True)
        if data.get('reuse_prestart_evidence'):
            candidates.insert(0,Path(data['reuse_prestart_evidence']))
        fields=('prediction.json','history_repair_shadow_v1_1.json','v4_speed_context.json','v4_aux_context.json','v4_integrated.json')
        if data.get('force_fresh') is True:
            candidates=[]
            state['reuse_reason']='FORCED_FRESH_HISTORY_PARITY'
        for original_path in dict.fromkeys(candidates):
            base=original_path.parent
            if not all((base/f).is_file() for f in fields):
                continue
            original=json.loads(original_path.read_text())
            prior=json.loads((base/'v4_integrated.json').read_text())
            if (original['race_id']!=state['race_id'] or prior.get('race_id')!=state['race_id']
                    or prior.get('version')!='turf_lab_v4_fully_integrated_1'
                    or prior.get('freshness')!='PRESTART_RESEARCH'
                    or datetime.now(timezone.utc)>=datetime.fromisoformat(original['scheduled_start'])):
                continue
            request_dir=root/(state['race_id']+'_reuse_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
            store=EvidenceStore(request_dir/'evidence',max_requests=2)
            programme=store.programme(day)
            if not programme: raise ValueError('No fresh programme for reuse')
            matches=[(m,c) for m,c in races(programme) if m['numOfficiel']==rn and c['numOrdre']==cn]
            if len(matches)!=1: raise ValueError('Race not found for reuse')
            m,c=matches[0]
            raw=store.race(day,rn,cn,'participants')
            fresh=live_record(day,m,c,(raw or {}).get('participants'),datetime.now(timezone.utc))
            old=original['target_snapshot']
            if not same_live_inputs(old,fresh):
                state['reuse_reason']='LIVE_FIELD_CHANGED'
                break
            dump(request_dir/'live_recheck.json',fresh)
            from turf_lab.v4_multifeature_inference import record as record_v4
            prices=None
            if data.get('quotes'):
                prices=request_dir/'quotes.json'
                dump(prices,data['quotes'])
                from turf_lab.v4_full_inference import verified_board
                try:
                    now=datetime.now(timezone.utc)
                    _,quote_status=verified_board(original,data['quotes'],now,now)
                    if quote_status!='PRESTART': raise ValueError('Quotes no longer fresh')
                except ValueError as error:
                    state['quotes_reason']=str(error)
                    prices=None
            out=request_dir/'v4_integrated.json'
            v4=record_v4(original_path,base/'history_repair_shadow_v1_1.json',
                         base/'v4_speed_context.json',base/'v4_aux_context.json',
                         quotes_file=prices,output=out)
            dump('reports/v4/latest.json',dict(v4,request_id=state['request_id']))
            state.update(status='SUCCESS',v4_status=v4['status'],v4_report=str(out),
                         reused_prestart_evidence=True,quotes_compared=prices is not None)
            state['completed_at']=datetime.now(timezone.utc).isoformat()
            dump('reports/operational/request_status.json',state)
            return
    except (ValueError,TypeError,KeyError,OSError,RuntimeError) as error:
        # Fresh full inference is still subject to all frozen gates.
        state['reuse_reason']=type(error).__name__+': '+str(error)
    try:
        from scripts.predict_operational import run
        path=run(values[0],int(values[1]),int(values[2]))
        # V4 source evidence lives OUTSIDE scripts/predict_operational.py
        # because its original V3 SHA is permanently frozen.
        try:
            from scripts.capture_v4_context import capture_from_original
            captured=capture_from_original(path)
            state['v4_feature_status']=captured['status']
            state['v4_money_evidence']=captured['money_evidence']
        except (ValueError,KeyError,TypeError,OSError,RuntimeError) as error:
            state['v4_feature_status']='BLOCKED_NO_BET'
            state['v4_feature_reason']=type(error).__name__+': '+str(error)
        record_history_repair_shadow(path, state)
        if data.get('quotes'):
            from turf_lab.operational_quotes import compare
            try:
                result=compare(json.loads(path.read_text()),data['quotes'])
            except (ValueError,KeyError,TypeError) as error:
                state['quotes_reason']=str(error)
                data.pop('quotes',None)
        if data.get('quotes'):
            dump(path.parent/'quotes.json',data['quotes'])
            dump(path.parent/'comparison.json',result)
            # Optional, isolated comparison: same frozen V2 weights applied to
            # both sports histories on exactly this verified prestart board.
            # Failure cannot alter existing market comparison or paper ticket.
            try:
                from turf_lab.value_history_pair import paired
                candidate_path = path.parent/'history_repair_shadow_v1_1.json'
                if not candidate_path.exists():
                    raise ValueError('No eligible prestart History Repair V1.1 sidecar')
                pair = paired(json.loads(path.read_text()),
                              json.loads(candidate_path.read_text()),
                              data['quotes'],result)
                if pair['status'] != 'PRESTART_PAIRED_ON_DEMAND':
                    raise ValueError('Candidate comparison was not computed before departure')
                dump(path.parent/'value_history_pair_v1.json',pair)
                state['value_history_pair_status']='PRESTART_RECORDED'
            except (ValueError, KeyError, TypeError, OSError) as error:
                state['value_history_pair_status']='UNAVAILABLE'
                state['value_history_pair_reason']=str(error)
            dump('reports/operational/latest_comparison.json',dict(result,request_id=state['request_id']))
            # Independently record the daily paper-ticket rule, even when an early
            # odds snapshot is not eligible for the prospective SG J-15 study.
            try:
                from turf_lab.daily_ticket import make_ticket,load_protocol
                ticket=make_ticket(json.loads(path.read_text()),data['quotes'],result,load_protocol())
                dump(path.parent/'daily_ticket.json',ticket)
                dump('reports/operational/latest_ticket.json',dict(ticket,request_id=state['request_id']))
                state['daily_ticket_status']='PAPER_RECORDED'
            except ValueError as error:
                state['daily_ticket_status']='UNAVAILABLE'
                state['daily_ticket_reason']=str(error)
            from turf_lab.sg_strategy_comparison import archive
            try:
                archive(json.loads(path.read_text()),data['quotes'])
                state['sg_comparison_status']='ARCHIVED'
            except ValueError as error:
                state['sg_comparison_status']='INELIGIBLE'
                state['sg_comparison_reason']=str(error)
        # The only user-facing V4 report. Required history repair cannot
        # silently fall back to V3. Older frozen outputs stay untouched.
        try:
            from turf_lab.v4_multifeature_inference import record as record_v4
            repair_file = path.parent/'history_repair_shadow_v1_1.json'
            speed_file = path.parent/'v4_speed_context.json'
            aux_file = path.parent/'v4_aux_context.json'
            if not repair_file.exists():
                raise ValueError('Required History Repair V1.1 unavailable')
            if not speed_file.exists():
                raise ValueError('Required prestart contextual chrono unavailable')
            if not aux_file.exists():
                raise ValueError('Required prior-class/gains/form/R evidence unavailable')
            # ONE V4 with 47 features and a trained reliability-conditioned
            # market correction. Never silently reintroduce an older engine.
            prices_file = path.parent/'quotes.json'
            if not prices_file.exists():
                prices_file = None
            if prices_file is not None:
                from turf_lab.v4_full_inference import verified_board
                try:
                    now=datetime.now(timezone.utc)
                    _,quote_status=verified_board(json.loads(path.read_text()),data['quotes'],now,now)
                    if quote_status!='PRESTART': raise ValueError('Quotes no longer fresh')
                except ValueError as error:
                    state['quotes_reason']=str(error)
                    prices_file=None
            v4 = record_v4(path,repair_file,speed_file,aux_file,prices_file)
            dump('reports/v4/latest.json',dict(v4,request_id=state['request_id']))
            state['v4_status'] = v4['status']
            state['v4_report'] = str(path.parent/'v4_integrated.json')
        except (ValueError,TypeError,KeyError,OSError,RuntimeError) as error:
            state['v4_status'] = 'BLOCKED_NO_BET'
            state['v4_reason'] = str(error)
            dump('reports/v4/latest.json',{'version':'turf_lab_v4_fully_integrated_1',
                'race_id':state['race_id'],'status':'BLOCKED_NO_BET',
                'recommendations_allowed':False,'decision':'NO BET',
                'reason':str(error),'single_public_response':True})
            raise RuntimeError('V4 blocked: '+str(error)) from error
        state.update(status='SUCCESS',prediction=str(path),quotes_compared=prices_file is not None)
        latest=json.loads(Path('reports/operational/latest.json').read_text())
        dump('reports/operational/latest.json',dict(latest,request_id=state['request_id']))
    except Exception as error:
        state.update(status='FAILED',error=str(error))
        dump('reports/v4/latest.json',{'version':'turf_lab_v4_fully_integrated_1',
            'race_id':state['race_id'],'request_id':state['request_id'],'status':'BLOCKED_NO_BET',
            'recommendations_allowed':False,'decision':'NO BET','reason':str(error)})
        raise
    finally:
        state['completed_at']=datetime.now(timezone.utc).isoformat()
        dump('reports/operational/request_status.json',state)

if __name__=='__main__':main()
