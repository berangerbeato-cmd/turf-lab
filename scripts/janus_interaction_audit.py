"""JANUS phase 2: descriptive matched interactions and adverse outcome profiles only."""
import gzip,hashlib,json,math
from collections import Counter,defaultdict,deque
from datetime import date
from itertools import groupby
from pathlib import Path
from dormant_data_audit import key,active

def races():
    seen=set();out=[]
    def add(r):
        if r['race_id'] in seen or r.get('country')!='FRA' or str(r.get('course',{}).get('specialite','')).upper() not in ('ATTELE','TROT_ATTELE'):return
        seen.add(r['race_id']); parts=[]; ranked=[]
        for p in active(r):
            inc=str(p.get('incident') or '').upper();rk=p.get('ordreArrivee')
            dq=inc.startswith('DISQUALIFIE') or inc=='DISTANCE'
            cls=not dq and isinstance(rk,int) and not isinstance(rk,bool) and rk>0
            kind='DQ' if dq else 'CLASSIFIED' if cls else 'STOPPED' if inc=='ARRETE' else 'FELL' if inc=='TOMBE' else 'OTHER_UNKNOWN'
            if cls:ranked.append(rk)
            age=p.get('age');age=age if isinstance(age,int) and not isinstance(age,bool) and 2<=age<=20 else None
            dr=p.get('driver');dr=' '.join(dr.upper().split()) if isinstance(dr,str) and dr.strip() else None
            if dr in ('INCONNU','UNKNOWN','-','N/A'):dr=None
            mark=p.get('driverChange')
            parts.append((key(p),kind,rk if cls else None,age,dr,mark if isinstance(mark,bool) else None,str(p.get('avisEntraineur') or '').upper()))
        ranked.sort();cut=ranked[int(.75*len(ranked))] if len(ranked)>=4 else None;last=ranked[-2] if len(ranked)>=4 else None
        out.append((r['date'],r['race_id'],[(h,k,int(rk<=3) if rk is not None else 0,int(rk>=cut) if rk is not None and cut is not None else None,int(rk>=last) if rk is not None and last is not None else None,a,d,m,op) for h,k,rk,a,d,m,op in parts]))
    for mf in sorted(Path('data').glob('month_*/manifest.json')):
        for f in json.loads(mf.read_text())['partitions']:
            raw=gzip.decompress(Path(f['file']).read_bytes())
            if hashlib.sha256(raw).hexdigest()!=f['sha256']:raise ValueError('digest')
            r=json.loads(raw)
            if r['race_id']!=f['race_id']:raise ValueError('race mismatch')
            add(r)
    for path in sorted(Path('data/history_updates').glob('*.json.gz')):
        for r in json.loads(gzip.decompress(path.read_bytes())).get('records',[]):add(r)
    return sorted(out)

PAIRS=[('long_rest','age8plus'),('trainer_negative','long_rest'),('trainer_negative','last_top3'),('driver_diff','repeated_DQ'),('declared_driver_change','repeated_DQ'),('last_rear','long_rest'),('short_rest','last_DQ')]
def main():
    hist=defaultdict(lambda:deque(maxlen=5));totals=defaultdict(Counter)
    profiles=defaultdict(Counter); overlap=defaultdict(Counter)
    stats=defaultdict(lambda:defaultdict(lambda:[0.,0.,0.,0.,0.,0]))
    for day, rr in groupby(races(),key=lambda x:x[0]):
        batch=list(rr);per='2022-2024' if day[:4]<='2024' else day[:4]
        pending=defaultdict(list)
        for _,rid,ps in batch:
            totals[per]['races']+=1
            g=defaultdict(lambda:[[0,0] for _ in range(4)])
            for h,k,top,rear,last2,age,dr,mark,op in ps:
                totals[per][k]+=1
                if h is not None and len(hist[h])>=3:
                    prior=list(hist[h]);prev=prior[-1];n=len(prior)
                    topn=sum(v[2] for v in prior);dqn=sum(v[1]=='DQ' for v in prior)
                    rearn=sum(v[3]==1 for v in prior);rear_known=sum(v[3] is not None for v in prior)
                    rest=(date.fromisoformat(day)-date.fromisoformat(prev[0])).days
                    f={'long_rest':int(rest>=45),'short_rest':int(rest<=7),'age8plus':int(age>=8) if age is not None else None,
                       'trainer_negative':1 if op=='NEGATIF' else 0 if op=='NEUTRE' else None,
                       'last_top3':prev[2],'last_DQ':int(prev[1]=='DQ'),'last_rear':prev[3],
                       'repeated_DQ':int(dqn>=2),
                       'driver_diff':int(dr!=prev[4]) if dr and prev[4] else None,
                       'declared_driver_change':int(mark) if mark is not None else None}
                    totals[per]['eligible_history']+=1
                    # Mutually exclusive outcome categories; histories describe associations, not causes.
                    if k=='DQ': label='DQ_after_DQ' if prev[1]=='DQ' else 'DQ_other_recent_DQ' if dqn else 'DQ_no_DQ_in_observed_window'
                    elif k=='CLASSIFIED' and rear==1:
                        label='rear_after_top3' if prev[2] else 'rear_with_repeated_prior_rear' if rearn>=2 else 'rear_other'
                    else:label=None
                    if label:
                        profiles[per][label]+=1
                        if f['long_rest']:overlap[per][label+'__long_rest']+=1
                        if f['trainer_negative']==1:overlap[per][label+'__negative_opinion']+=1
                    endpoints={'DQ_known':int(k=='DQ') if k in ('DQ','CLASSIFIED') else None,
                               'rear_classified':rear,'last2_classified':last2}
                    if k!='CLASSIFIED':endpoints['rear_classified']=None;endpoints['last2_classified']=None
                    for a,b in PAIRS:
                        if f[a] is None or f[b] is None:continue
                        cell=2*f[a]+f[b]
                        for end,y in endpoints.items():
                            if y is None:continue
                            for level,s in [('race',()),('race_form',(int(topn>0),))]:
                                v=g[(a,b,end,level,s)][cell];v[0]+=1;v[1]+=y
                if h is not None and k in ('DQ','CLASSIFIED'):pending[h].append((day,k,top,rear,dr))
            for (a,b,end,level,s),cells in g.items():
                w=min(x[0] for x in cells)
                if not w:continue
                v=stats[(per,a,b,end,level)][day];v[0]+=w;v[5]+=1
                for i,x in enumerate(cells):v[i+1]+=w*x[1]/x[0]
        for h,events in pending.items():
            if len(events)==1:hist[h].append(events[0])
            else:totals[per]['ambiguous_same_day_history_skipped']+=len(events)
    rows=[]
    for (period,a,b,end,level),days in sorted(stats.items()):
        vs=list(days.values());w=sum(x[0] for x in vs);rates=[sum(x[i+1] for x in vs)/w for i in range(4)]
        diff=rates[3]-rates[2]-rates[1]+rates[0];n=len(vs)
        se=math.sqrt(n/(n-1)*sum((x[4]-x[3]-x[2]+x[1]-diff*x[0])**2 for x in vs))/w if n>1 else None
        rows.append(dict(period=period,factor_a=a,factor_b=b,endpoint=end,matching=level,matched_weight=int(w),strata=sum(x[5] for x in vs),days=n,
                         rates_pct=[round(100*x,3) for x in rates],interaction_pp=round(100*diff,3),
                         approx_cluster_ci_pp=[round(100*(diff-1.96*se),3),round(100*(diff+1.96*se),3)] if se is not None else None))
    result={'method':'Four-way within-race matched retrospective descriptive comparisons. Cell order neither, B only, A only, both. Interaction on risk-difference scale = both - A only - B only + neither. Weight minimum cell count, common matched race (or same race and any prior top3 yes/no). History 3-5 dated known outcomes before day; same day ambiguous historical records excluded. Rear and last2 conditional on classified; DQ conditional on classifiable or DQ. Profiles restricted to eligible history.',
            'limits':['No causal claim or comparison against frozen V4. Archive retrospective opinion, driver and age data not universally time verified. Rare four-cell matched samples are selected, not population risks. Reused periods, multiple comparisons, approximate day clustered intervals not accounting for recurrent horses across days. Last-observed starts may omit unclassified races. Last quartile threshold rounded up; ties included.'],
            'totals':{k:dict(v) for k,v in totals.items()},'profiles':{k:dict(v) for k,v in profiles.items()},'profile_overlaps':{k:dict(v) for k,v in overlap.items()},'interactions':rows}
    Path('janus_phase2.json').write_text(json.dumps(result,indent=2))
    print('TOTALS',json.dumps(result['totals']),flush=True);print('PROFILES',json.dumps(result['profiles']),flush=True)
    for r in rows:
        if r['matched_weight']>=30:print('INTERACTION',json.dumps(r),flush=True)
if __name__=='__main__':main()
