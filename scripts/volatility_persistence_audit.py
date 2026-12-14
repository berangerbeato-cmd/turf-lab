"""Empirical volatility persistence study: retrospective aggregate only.
Under each horse, disjoint blocks of 5 past + 2 subsequent classified observations.
No forecasting actual target races; compare historical dispersion to future pair spread.
"""
import gzip,hashlib,json,math,statistics
from pathlib import Path
from collections import defaultdict,Counter
from itertools import groupby
from datetime import date
from dormant_data_audit import key,active

def valid_num(x):return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and x>0
def read_archive():
    seen=set();events=defaultdict(list);counts=Counter()
    def add(r):
        if r['race_id'] in seen or r.get('country')!='FRA' or str(r.get('course',{}).get('specialite','')).upper() not in ('ATTELE','TROT_ATTELE'):return
        seen.add(r['race_id']);counts['races']+=1
        ranked=[];timed={}
        for p in active(r):
            counts['active']+=1
            inc=str(p.get('incident') or '').upper();rank=p.get('ordreArrivee')
            if inc.startswith('DISQUALIFIE') or inc=='DISTANCE' or not isinstance(rank,int) or isinstance(rank,bool) or rank<=0:continue
            h=key(p)
            if h is None:continue
            ranked.append((p,h,rank))
            v,t,d=p.get('reductionKilometrique'),p.get('tempsObtenu'),p.get('handicapDistance') or r.get('distance_m')
            if all(valid_num(x) for x in (v,t,d)) and 60000<=v<=120000 and abs(v/(t*1000/d)-1)<=.01:timed[p['numPmu']]=v
        if len(ranked)<4:return
        sorted_ranks=sorted(x[2] for x in ranked)
        med=statistics.median(timed.values()) if len(timed)>=4 else None
        for p,h,rank in ranked:
            # midrank handles ties and rank gaps; larger means worse.
            pct=(sum(x<rank for x in sorted_ranks)+.5*(sum(x==rank for x in sorted_ranks)-1))/(len(ranked)-1)
            events[(h,'rank')].append((r['date'],float(pct)))
            counts['rank_observations']+=1
            if med and p['numPmu'] in timed:
                events[(h,'pace')].append((r['date'],100*math.log(timed[p['numPmu']]/med)))
                counts['pace_observations']+=1
    for mf in sorted(Path('data').glob('month_*/manifest.json')):
        for f in json.loads(mf.read_text())['partitions']:
            raw=gzip.decompress(Path(f['file']).read_bytes())
            if hashlib.sha256(raw).hexdigest()!=f['sha256']:raise ValueError('digest')
            r=json.loads(raw)
            if r['race_id']!=f['race_id']:raise ValueError('race mismatch')
            add(r)
    for path in sorted(Path('data/history_updates').glob('*.json.gz')):
        for r in json.loads(gzip.decompress(path.read_bytes())).get('records',[]):add(r)
    return events,dict(counts)
def period(d):return 'train' if d[:4]<='2024' else d[:4]
def make_blocks(events):
    blocks=defaultdict(list);skip=Counter()
    for (h,endpoint),seq in events.items():
        ordered=[]
        for day,g in groupby(sorted(seq),key=lambda x:x[0]):
            rows=list(g)
            if len(rows)!=1:skip['ambiguous_same_day']+=len(rows);continue
            ordered.append(rows[0])
        # Every horse contributes non-overlapping blocks; no target or future
        # can enter the previous five observations. No cross-period target pair.
        for i in range(0,len(ordered)-6,7):
            block=ordered[i:i+7];past=block[:5];future=block[5:]
            if period(future[0][0])!=period(future[1][0]):skip['cross_period_pair']+=1;continue
            # limit stale windows; ages of 5 prior observations and future pair.
            if (date.fromisoformat(future[0][0])-date.fromisoformat(past[0][0])).days>365 or (date.fromisoformat(future[1][0])-date.fromisoformat(future[0][0])).days>180:
                skip['stale']+=1;continue
            vals=[x[1] for x in past];m=statistics.mean(vals);s=statistics.stdev(vals)
            # Fixed ability bands known before pair. Rank is bounded so mean matters.
            band=min(4,int(m*5)) if endpoint=='rank' else max(-3,min(3,math.floor(m/2)))
            blocks[(endpoint,period(future[0][0]))].append((h,band,s,abs(future[1][1]-future[0][1])))
    return blocks,dict(skip)
def evaluate(blocks):
    result={}
    for end in ('rank','pace'):
        train=blocks[(end,'train')];by=defaultdict(list)
        for h,b,s,y in train:by[b].append((s,y))
        # Fixed development medians and conditional expected dispersion by
        # historic average performance band, no data-dependent test selection.
        fit={}
        for b,v in by.items():
            if len(v)<100:continue
            med=statistics.median(x[0] for x in v);lo=[y for s,y in v if s<=med];hi=[y for s,y in v if s>med]
            if min(len(lo),len(hi))<40:continue
            fit[b]={'median_sd':med,'baseline':statistics.mean(y for _,y in v),'low':statistics.mean(lo),'high':statistics.mean(hi)}
        res={'fit':fit,'periods':{}}
        for per in ('train','2025','2026'):
            rows=blocks[(end,per)]; strata=defaultdict(lambda:[[],[]]);errors=[];nh=set()
            for h,b,s,y in rows:
                if b not in fit:continue
                f=fit[b];hi=int(s>f['median_sd']);strata[b][hi].append(y)
                base=f['baseline'];alt=f['high' if hi else 'low']
                errors.append((h,(y-base)**2,(y-alt)**2));nh.add(h)
            w=lh=hh=0.
            for lo,hi in strata.values():
                k=min(len(lo),len(hi))
                if not k:continue
                w+=k;lh+=k*statistics.mean(lo);hh+=k*statistics.mean(hi)
            if not errors or not w:continue
            n=len(errors);m0=statistics.mean(x[1] for x in errors);m1=statistics.mean(x[2] for x in errors);delta=m1-m0
            clusters=defaultdict(list)
            for h,a,b in errors:clusters[h].append(b-a)
            nc=len(clusters)
            se=math.sqrt(nc/(nc-1)*sum((sum(v)-len(v)*delta)**2 for v in clusters.values()))/n if nc>1 else None
            res['periods'][per]={'blocks':n,'horses':len(nh),'matched_weight':int(w),'low_volatility_mean_future_spread':lh/w,'high_volatility_mean_future_spread':hh/w,
               'relative_future_spread_increase':hh/lh-1 if lh else None,'baseline_mse':m0,'volatility_mse':m1,'delta_mse':delta,'relative_mse_improvement':1-m1/m0 if m0 else None,
               'approx_horse_cluster_delta_mse_ci':[delta-1.96*se,delta+1.96*se] if se is not None else None}
        result[end]=res
    return result
def main():
    events,counts=read_archive();blocks,skip=make_blocks(events);out={'status':'RETROSPECTIVE_DESCRIPTIVE','counts':counts,'skipped':skip,
      'method':'Independent 5+2 classified-output blocks per horse. Rank percentile or log pace ratio to same-race median, all timestamps strictly increasing. Prior volatility SD and prior mean; frozen development conditional medians/expected pair spread. Pair spread avoids fitting variability around the same estimated mean. Non-overlapping windows, target pair stays in same chronological period.',
      'limits':['Classified starts only, no conclusions on DQ or missing outcomes. Relative pace is a field-normalized proxy, not a pure physical ability measure; timing validation and availability filter restrict sample.',
                'Data are retrospective, periods reused. Historical windows can omit unobserved starts. Same-race dependence not represented in approximate horse-cluster CI. No V4 prediction comparison or causal inference.'],
      'results':evaluate(blocks)}
    Path('volatility_persistence.json').write_text(json.dumps(out,indent=2));print(json.dumps(out),flush=True)
if __name__=='__main__':main()
