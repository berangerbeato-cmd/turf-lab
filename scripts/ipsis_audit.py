"""IPSIS retrospective historical ablation: individual percentile vs raw form.
No live output, operational changes or new collection. Same frozen V4 cohort.
"""
import json, math, gc
from collections import defaultdict, Counter
from datetime import date,timedelta
from itertools import groupby
from pathlib import Path
import numpy as np
from scripts.janus_model_evaluation import rebuild, winner_fit, win_losses
from turf_lab.month_history import identity
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import apply_context,predict_dq
from turf_lab.pilot import probabilities

def personal(values):
    # Three latest known results versus preceding 5..12 known results.
    if len(values)<8:return [0.,0.,0.,0.,0.]
    recent=values[-3:]; old=values[:-3][-12:]
    a=sum(recent)/3;b=sum(old)/len(old)
    # Percentile average with ties at midpoint. DQ = 0, no unknown invented.
    dna=sum((sum(v<x for v in old)+.5*sum(v==x for v in old))/len(old) for x in recent)/3-.5
    return [1.,a,b,(a-b),dna]

def extract(order,records):
    targets={r['race_id']:r for rows in order.values() for r in rows}
    out={};hist=defaultdict(list);counts=Counter()
    for day,items in groupby(sorted(records,key=lambda r:(r['date'],r['race_id'])),key=lambda r:r['date']):
        batch=list(items);cutoff=(date.fromisoformat(day)-timedelta(days=365)).isoformat()
        for r in batch:
            if r['race_id'] not in targets:continue
            for h in targets[r['race_id']]['runners']:
                if h['non_runner']:continue
                vals=[v for d,v in hist[h['horse_id']] if d>=cutoff]
                out[(r['race_id'],h['number'])]=personal(vals)
        pending=defaultdict(list)
        for r in batch:
            ps=[p for p in r['participants'] if p.get('statut')!='NON_PARTANT'];n=len(ps)
            if n<2:continue
            for p in ps:
                h=identity(p);k=p.get('ordreArrivee');inc=str(p.get('incident') or '').upper()
                if inc.startswith('DISQUALIFIE') or inc=='DISTANCE':v=0.
                elif type(k)==int and 1<=k<=n:v=(n-k+1)/n
                else:counts['unknown_or_invalid']+=1;continue
                pending[h].append(v)
        for h,vs in pending.items():
            if len(vs)!=1:counts['ambiguous_same_day']+=len(vs);continue
            hist[h].append((day,vs[0]));counts['known_past_results']+=1
    return out,dict(counts)

def matrices(order,features):
    model,lock=frozen();activation,bundle,_=activated();win=model['winner'];res={}
    for split,rows in order.items():
        dq=predict_dq(rows,bundle['disqualification']);x=[];v=[];y=[];d=[];sizes=[];raw=[]
        for r in rows:
            hs=[h for h in r['runners'] if not h['non_runner']]
            if any(len(h['features'])!=47 for h in hs):raise ValueError('width')
            p=probabilities(r,win['model']);z={h['number']:max(1e-15,p[h['number']])**(1/win['temperature']) for h in hs}
            norm=sum(z.values());z={n:t/norm for n,t in z.items()}
            z,_=apply_context(z,r['venue'],r['start_type'],r['distance_m'],bundle['race_context'])
            z=residual_dq(z,dq[r['race_id']],activation['coefficient'])
            sizes.append(len(hs))
            for h in hs:
                x.append(features[(r['race_id'],h['number'])]);v.append(math.log(max(1e-15,z[h['number']])*len(hs)))
                y.append(int(h['won']));d.append(r['date']);raw.append([np.nan if a is None else float(a) for a in h['features']])
        res[split]=dict(X=np.array(x),V=np.array(v),Y=np.array(y),D=np.array(d),S=np.array(sizes),raw=np.array(raw))
        print('MATRIX',split,len(sizes),len(y),float(np.mean(res[split]['X'][:,0])),flush=True)
    return res

def design(d,kind):
    x=d['X'];v=d['V']
    # identical availability indicator in every augmented comparison; zero values on missing.
    if kind=='V4':return v[:,None]
    if kind=='V4_coverage':return np.c_[v,x[:,0]]
    if kind=='V4_raw':return np.c_[v,x[:,:3]]
    if kind=='V4_EGO':return np.c_[v,x[:,0],x[:,3]]
    if kind=='V4_DNA':return np.c_[v,x[:,0],x[:,4]]
    if kind=='V4_IPSIS':return np.c_[v,x[:,0],x[:,3:5]]
    if kind=='V4_raw_plus_DNA':return np.c_[v,x[:,:3],x[:,4]]
    raise ValueError(kind)

def subset(d,mask):
    starts=np.r_[0,np.cumsum(d['S'])[:-1]]
    assert np.all(np.repeat(mask[starts],d['S'])==mask)
    return {**{k:d[k][mask] for k in ('V','X','Y','D','raw')},'S':d['S'][mask[starts]]}

def ci(delta,days):
    groups=defaultdict(list)
    for day,v in zip(days,delta):groups[day].append(v)
    u=np.array([sum(v)-len(v)*delta.mean() for v in groups.values()])
    se=np.sqrt(len(u)/(len(u)-1)*np.sum(u**2))/len(delta)
    return [float(delta.mean()-1.96*se),float(delta.mean()+1.96*se)]

def corr(d):
    # correlation on development data, observed coverage only; diagnostics, not selection.
    out={}
    for j,key in [(3,'EGO'),(4,'DNA')]:
        vals=[]
        for i in range(47):
            m=(d['X'][:,0]==1)&np.isfinite(d['raw'][:,i])
            a=d['X'][m,j];b=d['raw'][m,i]
            if len(a)>100 and np.std(a)>0 and np.std(b)>0:
                vals.append({'feature_index_0_based':i,'pearson_r':float(np.corrcoef(a,b)[0,1]),'n':len(a)})
        out[key]=sorted(vals,key=lambda c:abs(c['pearson_r']),reverse=True)[:5]
    return out

def main():
    assert personal([0,0,0,0,0,1,1,1])==[1.,1.,0.,1.,.5]
    assert personal([.5]*8)==[1.,.5,.5,0.,0.]
    assert personal([1]*7)==[0.]*5
    order,records,_=rebuild();features,counts=extract(order,records)
    del records;gc.collect()
    m=matrices(order,features);del order,features;gc.collect()
    va=m['validation'];fit=subset(va,va['D']<'2025-07-01')
    tests={'2025_H2':subset(va,va['D']>='2025-07-01'),'2026_Jan_Sep':m['test']}
    kinds=['V4','V4_coverage','V4_raw','V4_EGO','V4_DNA','V4_IPSIS','V4_raw_plus_DNA']
    weights={k:winner_fit(design(fit,k),fit['Y'],fit['S']) for k in kinds}
    result={}
    for period,d in tests.items():
        starts=np.r_[0,np.cumsum(d['S'])[:-1]];days=d['D'][starts]
        losses={k:win_losses(design(d,k),weights[k],d['Y'],d['S']) for k in kinds}
        row={}
        for k in kinds:
            loss=losses[k];r={'log_loss':float(loss.mean())}
            if k!='V4':
                ref=losses['V4'];delta=loss-ref
                r.update(relative_gain_vs_V4=float(1-loss.mean()/ref.mean()),delta_vs_V4_ci=ci(delta,days))
            if k not in ('V4','V4_coverage'):
                ref=losses['V4_coverage'];r.update(relative_gain_vs_coverage=float(1-loss.mean()/ref.mean()),delta_vs_coverage_ci=ci(loss-ref,days))
            if k=='V4_raw_plus_DNA':
                ref=losses['V4_raw'];r.update(relative_gain_vs_raw=float(1-loss.mean()/ref.mean()),delta_vs_raw_ci=ci(loss-ref,days))
            row[k]=r
        result[period]={'races':len(starts),'runners':len(d['Y']),'coverage':float(d['X'][:,0].mean()),'models':row}
    # Strict practical criterion chosen before results; 0.5% relative improvement in both, CI excludes zero.
    gate=all(v['models']['V4_IPSIS']['relative_gain_vs_V4']>=.005 and v['models']['V4_IPSIS']['delta_vs_V4_ci'][1]<0 for v in result.values())
    output={'status':'EXPLORATORY_REUSED_HISTORICAL','formula':'score=(active_field_size-rank+1)/active_field_size for classified, zero for DQ, unknown omitted. 3 latest known vs 5..12 preceding known in prior 365 days. EGO=recent mean minus older mean. DNA=average personal midrank percentile of recent vs older minus 0.5. No same-day outcomes used.','counts':counts,'fit_races':len(fit['S']),'results':result,'correlation_with_frozen_47':corr(m['train']),'weights':{k:v.tolist() for k,v in weights.items()},'practical_gate_0_5_pct_both_periods':gate,'limitations':['V4 sports score reconstructed from locked historical features, not original real-time forecasts. All variants recalibrated on 2025 H1, chronological tests 2025 H2 and Jan-Sep 2026 previously inspected, not prospective; no model promotion.','Unknown outcomes omitted; potentially incomplete history; coverage included separately. Rank score is field-size normalized but not opponent strength or pure ability.','CI day-cluster approximate, repeated horses not fully accounted for; secondary ablations exploratory. No odds or live output; no change to operational models.']}
    Path('ipsis_results.json').write_text(json.dumps(output,indent=2));print(json.dumps(output,indent=2),flush=True)
if __name__=='__main__':main()
