"""Strictly 50-input fully refitted sporting research candidate. No live or market output."""
import gc,json,math,hashlib
from pathlib import Path
from collections import defaultdict,Counter
from itertools import groupby
import numpy as np
from scipy.special import expit
from scipy.optimize import minimize_scalar
from scripts.janus_model_evaluation import rebuild,logistic_fit
from scripts.v4_enriched_research import read_raw
from scripts.train_v4_full import fit_ranker,add_truth,rank_top5,read_original_v3_test
from turf_lab.fast_logit import fit as fit_sport
from turf_lab.available_history_research import calibrate_temperature
from turf_lab.full_history_evaluation import temper,score,paired
from turf_lab.pilot import active,probabilities,vector
from turf_lab.ranking_research import finish
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import dq_label,predict_dq,fit_context_temperatures,apply_context

ROOT=Path('full50_artifact')
NAMES=['trainer_opinion_ordinal','owner_prior_shrunk_rank_residual','relative_race_level']
def save(name,o):
    ROOT.mkdir(exist_ok=True)
    (ROOT/name).write_text(json.dumps(o,indent=2,allow_nan=False))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def scalar_features(order,raw):
    targets={r['race_id']:r for rows in order.values() for r in rows}
    owner=defaultdict(lambda:[0.,0]);prize=defaultdict(lambda:[0.,0]);cat=defaultdict(lambda:[0.,0])
    counts=defaultdict(Counter)
    for day,iterator in groupby(raw,key=lambda r:r['date']):
        batch=list(iterator)
        for r in batch:
            rid=r['race_id']
            if rid not in targets:continue
            _,lp,cl,_,_=r['desc'];by={p['number']:p for p in r['participants']}
            for h in targets[rid]['runners']:
                if len(h['features'])!=47:raise ValueError('base width')
                p=by[h['number']];horse=p['horse'];assert horse==h['horse_id']
                op={'POSITIF':1.,'NEUTRE':0.,'NEGATIF':-1.}.get(p['op'])
                owner_ok=p['owner'] is not None and p['owner']!=p['trainer']
                s=owner[p['owner']] if owner_ok else [0.,0]
                own=s[0]/(s[1]+20) if owner_ok and s[1] else None
                # One level scalar: log2 prize ratio and inverse letter-category shift,
                # averaged if both are known. Positive = higher prize/stronger class
                # relative to the horse's previous observed engagements.
                level=[]
                pp=prize[horse];cc=cat[horse]
                if lp is not None and pp[1]:level.append((lp-pp[0]/pp[1])/math.log(2))
                if cl is not None and cc[1]:level.append(cc[0]/cc[1]-cl)
                lev=sum(level)/len(level) if level else None
                h['features']=list(h['features'])+[op,own,lev]
                if not h['non_runner']:
                    c=counts[day[:4]];c['runners']+=1
                    for name,v in zip(NAMES,(op,own,lev)):c[name]+=v is not None
        for r in batch:
            _,lp,cl,_,_=r['desc'];ps=[p for p in r['participants'] if p['status']!='NON_PARTANT'];n=len(ps)
            if n<2:continue
            for p in ps:
                h=p['horse'];inc=p['incident'];k=p['rank'];fault=inc.startswith('DISQUALIFIE') or inc=='DISTANCE'
                if lp is not None:prize[h][0]+=lp;prize[h][1]+=1
                if cl is not None:cat[h][0]+=cl;cat[h][1]+=1
                if p['owner'] and (fault or type(k)==int and 1<=k<=n):
                    v=-.5 if fault else (n-k)/(n-1)-.5
                    owner[p['owner']][0]+=v;owner[p['owner']][1]+=1
    assert all(len(h['features'])==50 for rows in order.values() for r in rows for h in r['runners'])
    return {k:dict(v) for k,v in counts.items()}
def bare47(r):
    return dict(r,runners=[dict(h,features=h['features'][:47]) for h in r['runners']])
def dq_fit(rows,official,transform):
    x=[];y=[]
    for r in rows:
        by={p['numPmu']:p for p in official[r['race_id']]['participants']}
        for h in active(r):
            label=dq_label(by[h['number']])
            if label is not None:x.append(vector(h['features'],transform));y.append(label)
    w=logistic_fit(np.array(x),np.array(y),ridge=.003)
    return {'weights':w.tolist(),'transform':transform,'features':50,'known_runners':len(y)}
def dq_new(rows,model):
    w=np.array(model['weights']);out={}
    for r in rows:
        hs=active(r);x=np.array([vector(h['features'],model['transform']) for h in hs])
        p=expit(w[0]+x@w[1:])
        out[r['race_id']]={h['number']:float(np.clip(v,1e-8,1-1e-8)) for h,v in zip(hs,p)}
    return out
def context(rows,pp,model):
    res=[]
    for r,p in zip(rows,pp):
        a,_=apply_context({h['number']:p[h['number']] for h in active(r)},r['venue'],r['start_type'],r['distance_m'],model)
        res.append(a)
    return res
def tilt(rows,pp,dq,c):
    out=[]
    for r,p in zip(rows,pp):
        q=residual_dq(p,dq[r['race_id']],float(c))
        out.append({**q,**{h['number']:0. for h in r['runners'] if h['non_runner']}})
    return out
def fit_tilt(rows,pp,dq):
    winners=[next(h['number'] for h in active(r) if h['won']) for r in rows]
    def objective(c):
        return float(np.mean([-math.log(max(1e-15,q[w])) for q,w in zip(tilt(rows,pp,dq,c),winners)]))+.01*c*c
    opt=minimize_scalar(objective,bounds=(-1,1),method='bounded')
    if not opt.success:raise ValueError('DQ tilt fit')
    return float(opt.x)
def baseline_v4(rows):
    model,_=frozen();a,b,_=activated()
    dq=predict_dq(rows,b['disqualification'])
    p=temper(rows,[probabilities(r,model['winner']['model']) for r in rows],model['winner']['temperature'])
    return tilt(rows,context(rows,p,b['race_context']),dq,a['coefficient'])
def ranking_metrics(rows,ranked):
    # aggregate overlap only; no individual selections exported
    parts={str(k):[] for k in (3,4,5)}
    for r,seq in zip(rows,ranked):
        nums=[p['number'] for p in active(r)]
        truth=[nums[i] for i in r['true_top5_index']]
        for k in (3,4,5):parts[str(k)].append(len(set(seq[:k])&set(truth[:k])))
    return {k:{'races':len(v),'mean_overlap':float(np.mean(v)),'exact_count':int(sum(x==int(k) for x in v)),'exact_rate':float(np.mean(np.array(v)==int(k)))} for k,v in parts.items()}
def main():
    order,records,manifest=rebuild()
    raw=read_raw(records);counts=scalar_features(order,raw);del raw;gc.collect()
    official={r['race_id']:r for r in records};truth={r['race_id']:finish(r['participants']) for r in records}
    train=order['train'];early=[r for r in order['validation'] if r['date']<'2025-07-01'];late=[r for r in order['validation'] if r['date']>='2025-07-01'];test=order['test']
    policy=json.loads(Path('config/v4_multifeature_training.json').read_text())
    # All coefficients refit from zero using same 47-feature training algorithm and hyperparameters.
    winner=fit_sport(train,policy['winner_l2'],policy['winner_iterations'],policy['winner_learning_rate'])
    temp=calibrate_temperature(early,[probabilities(r,winner) for r in early])
    save('winner.json',{'model':winner,'temperature':temp,'features':50,'new_features':NAMES})
    print('WINNER50_FIT',len(train),temp,flush=True)
    ranking=fit_ranker(add_truth(train,truth),add_truth(early,truth),policy)
    assert len(ranking['mean'])==50
    save('ranking.json',ranking);print('RANKING50_FIT',flush=True)
    dq=dq_fit(train,official,winner['transform']);save('dq.json',dq);print('DQ50_FIT',flush=True)
    p=temper(early,[probabilities(r,winner) for r in early],temp)
    ctx=fit_context_temperatures(early,p)
    c=fit_tilt(early,context(early,p,ctx),dq_new(early,dq))
    save('context.json',{'context':ctx,'dq_tilt':c});print('SPORT50_CALIBRATED',flush=True)
    # freeze before computing validation or test performance
    lock={'version':'V4_50_FULL_SPORT_RESEARCH','status':'FROZEN_RESEARCH_NOT_ACTIVATED','features':50,'new_features':NAMES,
          'source_hashes':{f:sha(f) for f in ['scripts/v4_full50_research.py','scripts/v4_enriched_research.py','models/v4_multifeature/frozen_before_test.json','reports/full_history/datasets/manifest.json']},
          'model_hashes':{n:sha(ROOT/n) for n in ('winner.json','ranking.json','dq.json','context.json')},
          'dataset_hashes':{k:v['sha256'] for k,v in manifest['splits'].items()},
          'training_period':'2022-03..2024-12','calibration_period':'2025-H1','evaluation_periods':['2025-H2','2026-Jan-Sep'],
          'production_changed':False,'recommendations_allowed':False,'market_refit':False}
    save('frozen.json',lock)
    base,_=frozen();v3=read_original_v3_test();evaluation={}
    for name,rows in [('2025_H2',late),('2026_Jan_Sep',test)]:
        old=[bare47(r) for r in rows]
        old_raw=temper(old,[probabilities(r,base['winner']['model']) for r in old],base['winner']['temperature'])
        p0=baseline_v4(old)
        new_raw=temper(rows,[probabilities(r,winner) for r in rows],temp)
        p1=tilt(rows,context(rows,new_raw,ctx),dq_new(rows,dq),c)
        r={'races':len(rows),'winner_V4_47_raw':score(old,old_raw)['overall'],'winner_V4_47_integrated':score(old,p0)['overall'],
           'winner_50_raw':score(rows,new_raw)['overall'],'winner_50_integrated':score(rows,p1)['overall'],
           'paired_integrated':paired(rows,p0,p1,repetitions=500)}
        t50=add_truth(rows,truth);t47=add_truth(old,truth)
        r['ranking_50']=ranking_metrics(t50,[rank_top5(a,ranking) for a in t50])
        r['ranking_47']=ranking_metrics(t47,[rank_top5(a,base['ranking']) for a in t47])
        if name.startswith('2026'):
            assert set(v3)=={a['race_id'] for a in rows}
            p3=[v3[a['race_id']] for a in rows]
            assert all(set(p)=={h['number'] for h in a['runners']} for p,a in zip(p3,rows))
            r['winner_V3_frozen']=score(rows,p3)['overall']
        evaluation[name]=r;print('EVAL',name,json.dumps(r),flush=True)
    save('evaluation.json',{'status':'RESEARCH_RETRAINING_COMPLETE','coverage':counts,'train_races':len(train),'calibration_races':len(early),'evaluation':evaluation,'limitations':['Exactly 50 raw input variables (model internally also encodes missingness, as V4 did). Three condensed indicators differ from the 10-input shadow; no transfer of its gain is assumed.','Training fresh sports winner, five conditional order heads, DQ and context/tilt. Market correction is not part of this sports-only candidate, no odds or live output.','Top3/4/5 aggregate overlap uses same greedy stage order for both ranking models, not active V4 joint unordered selection.','Historic declarations are retrospective, prestart coverage not fully proven, 2025-H2/2026 reused. No operational activation until prospective test and explicit review.']})
if __name__=='__main__':main()
