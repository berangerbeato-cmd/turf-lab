"""Retrospective number-label frequency audit; no horse attributes or forecasts."""
import gzip,hashlib,json,math
from collections import defaultdict,Counter
from pathlib import Path
from statistics import mean

def main():
    seen=set();counts=Counter();stats=defaultdict(lambda:[0,0.,0.,0.,0.])
    # count, hits, fair expected count, fair null variance, race count
    def add(r):
        if r['race_id'] in seen or r.get('country')!='FRA' or str(r.get('course',{}).get('specialite','')).upper() not in ('ATTELE','TROT_ATTELE'):return
        seen.add(r['race_id']);counts['races_seen']+=1
        ps=[p for p in r.get('participants',[]) if p.get('statut')!='NON_PARTANT']
        if len(ps)<5 or len({p.get('numPmu') for p in ps})!=len(ps) or any(not isinstance(p.get('numPmu'),int) or isinstance(p.get('numPmu'),bool) or p['numPmu']<=0 for p in ps):
            counts['invalid_number_field']+=1;return
        winners=[]
        ranks={}
        for p in ps:
            rk=p.get('ordreArrivee');inc=str(p.get('incident') or '').upper()
            if isinstance(rk,int) and not isinstance(rk,bool) and rk>0 and not (inc.startswith('DISQUALIFIE') or inc=='DISTANCE'):
                ranks[p['numPmu']]=rk
                if rk==1:winners.append(p['numPmu'])
        if len(winners)!=1:
            counts['not_unique_winner']+=1;return
        period='2022-2024' if r['date'][:4]<='2024' else r['date'][:4]
        mode=str(r.get('start_type') or 'UNKNOWN').upper()
        n=len(ps)
        counts['eligible_winner_races']+=1
        for k in (1,3,5):
            # Require exactly k classified ranks <= k; neither DQ nor missing ranks count.
            top={num for num,rk in ranks.items() if rk<=k}
            if len(top)!=k:
                counts['incomplete_or_tied_top'+str(k)]+=1;continue
            counts['eligible_top'+str(k)+'_races']+=1
            base=k/n
            for p in ps:
                num=p['numPmu'];hit=int(num in top)
                # Compare within the actual active number set. No horse information
                # is used in the fair-label reference.
                for per in ('all',period):
                    for m in ('all',mode):
                        for sz in ('all',str(n)):
                            v=stats[(per,m,sz,k,num)];v[0]+=1;v[1]+=hit;v[2]+=base;v[3]+=base*(1-base);v[4]+=1
    for mf in sorted(Path('data').glob('month_*/manifest.json')):
        for f in json.loads(mf.read_text())['partitions']:
            raw=gzip.decompress(Path(f['file']).read_bytes())
            if hashlib.sha256(raw).hexdigest()!=f['sha256']:raise ValueError('digest')
            r=json.loads(raw)
            if r['race_id']!=f['race_id']:raise ValueError('race mismatch')
            add(r)
    for path in sorted(Path('data/history_updates').glob('*.json.gz')):
        for r in json.loads(gzip.decompress(path.read_bytes())).get('records',[]):add(r)
    rows=[]
    for (period,mode,size,k,num),(n,h,e,var,_) in sorted(stats.items()):
        rows.append(dict(period=period,start_type=mode,field_size=size,top=k,number=num,appearances=int(n),observed=int(h),expected=round(e,4),
            observed_pct=round(100*h/n,4),expected_pct=round(100*e/n,4),difference_pp=round(100*(h-e)/n,4),observed_expected_ratio=round(h/e,5),nominal_equal_label_z=round((h-e)/math.sqrt(var),3) if var>0 else None))
    result={'method':'Observed historical frequency of runner-number labels among official top-k classified ranks. Equal-label null per eligible race assigns k/N to each active number. Stratified by date period, declared start type, actual number of active runners. No horse attributes or live predictions. Exclude ambiguous rank outcomes separately.',
       'limits':['Number assignment is not randomized; results may reflect handicap, earnings, draw, race class and other unmeasured covariates, not numeric properties. placeCorde may duplicate numPmu, not validated physical slot.',
                 'Null z scores descriptive, not corrected for many comparisons, repeated horses or dependence across races. Archive 2022–2026 covers available PMU records only. No causal claim or betting inference.'],
       'counts':dict(counts),'rows':rows}
    Path('number_frequency_results.json').write_text(json.dumps(result,indent=2));print('COUNTS',counts,flush=True)
    for r in rows:
        if r['period']=='all' and r['field_size']=='all' and r['top']==1:print(r,flush=True)
if __name__=='__main__':main()
