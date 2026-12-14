"""JANUS: retrospective descriptive study of different adverse outcomes.
No predictions, no bets, no production changes; within-race matched contrasts.
"""
import gzip, hashlib, json, math
from collections import Counter, defaultdict, deque
from datetime import date
from itertools import groupby
from pathlib import Path
from statistics import mean
from dormant_data_audit import key, active

def read_races():
    seen=set(); races=[]
    def add(r):
        if r['race_id'] in seen: return
        if r.get('country')!='FRA' or str(r.get('course',{}).get('specialite','')).upper() not in ('ATTELE','TROT_ATTELE'): return
        seen.add(r['race_id'])
        ps=active(r); ranked=[]
        for p in ps:
            inc=str(p.get('incident') or '').upper()
            rk=p.get('ordreArrivee')
            dq=inc.startswith('DISQUALIFIE') or inc=='DISTANCE'
            if not dq and isinstance(rk,int) and not isinstance(rk,bool) and rk>0: ranked.append(rk)
        ranked.sort()
        # Ties at cutoff included; ranks need not be consecutive.
        rear_cut=ranked[int(.75*len(ranked))] if len(ranked)>=4 else None
        last_cut=ranked[-2] if len(ranked)>=4 else None
        parts=[]
        for p in ps:
            inc=str(p.get('incident') or '').upper()
            rk=p.get('ordreArrivee')
            dq=inc.startswith('DISQUALIFIE') or inc=='DISTANCE'
            cls=not dq and isinstance(rk,int) and not isinstance(rk,bool) and rk>0
            kind='DQ' if dq else 'CLASSIFIED' if cls else 'OTHER_OR_UNKNOWN'
            parts.append((key(p),kind,int(rk<=3) if cls else 0,
                          int(rk>=rear_cut) if cls and rear_cut is not None else None,
                          int(rk>=last_cut) if cls and last_cut is not None else None,
                          str(p.get('avisEntraineur') or '').upper(),inc))
        races.append((r['date'],r['race_id'],parts))
    for manifest in sorted(Path('data').glob('month_*/manifest.json')):
        for f in json.loads(manifest.read_text())['partitions']:
            raw=gzip.decompress(Path(f['file']).read_bytes())
            if hashlib.sha256(raw).hexdigest()!=f['sha256']: raise ValueError('digest mismatch')
            r=json.loads(raw)
            if r['race_id']!=f['race_id']: raise ValueError('race mismatch')
            add(r)
    for path in sorted(Path('data/history_updates').glob('*.json.gz')):
        for r in json.loads(gzip.decompress(path.read_bytes())).get('records',[]): add(r)
    return sorted(races)

def band(n): return min(n,2)
def sign(x): return int(x) if x is not None else None
def candidates(hist,day,opinion):
    # At most five strictly previous dated, classified/DQ observations.
    h=list(hist); n=len(h); last=h[-1]
    dqs=sum(x[1]=='DQ' for x in h); tops=sum(x[2] for x in h)
    rears=sum(x[3]==1 for x in h); knownrear=sum(x[3] is not None for x in h)
    # A matched comparison does not imply causation; outcome kinds remain separate.
    rest=(date.fromisoformat(day)-date.fromisoformat(last[0])).days
    return (n,band(tops),band(dqs),band(rears)), {
      'last_DQ':int(last[1]=='DQ'),
      'repeated_DQ':int(dqs>=2),
      'last_rear':last[3],
      'repeated_rear':int(rears>=2) if knownrear>=3 else None,
      'mixed_top3_and_rear':int(tops>=1 and rears>=1) if knownrear>=2 else None,
      'last_top3':last[2],
      'rest_45d_plus':int(rest>=45),
      'rest_7d_or_less':int(rest<=7),
      'trainer_negative_vs_neutral':1 if opinion=='NEGATIF' else 0 if opinion=='NEUTRE' else None,
      'trainer_positive_vs_neutral':1 if opinion=='POSITIF' else 0 if opinion=='NEUTRE' else None,
    }

def main():
    hist=defaultdict(lambda:deque(maxlen=5)); totals=defaultdict(Counter)
    incidents=Counter(); stats=defaultdict(lambda:defaultdict(lambda: [0.,0.,0.,0,0,0]))
    # Each day stores matched weight, exposed/control weighted outcome, strata and counts.
    for day, rr in groupby(read_races(),key=lambda x:x[0]):
        batch=list(rr); period='2022-2024' if day[:4]<='2024' else day[:4]
        pending=[]
        for _,rid,ps in batch:
            totals[period]['races']+=1
            g=defaultdict(lambda:[[0,0],[0,0]])
            for ident,kind,top,rear,last2,opinion,inc in ps:
                totals[period][kind]+=1
                if inc: incidents[inc]+=1
                if ident and len(hist[ident])>=3:
                    totals[period]['with_3_prior_known']+=1
                    strata, cand=candidates(hist[ident],day,opinion)
                    outcomes={'DQ': int(kind=='DQ') if kind!='OTHER_OR_UNKNOWN' else None,
                              'rear_quartile_classified':rear, 'last2_classified':last2}
                    if kind=='DQ': outcomes['rear_quartile_classified']=None;outcomes['last2_classified']=None
                    for feature,x in cand.items():
                        if x is None:continue
                        for endpoint,y in outcomes.items():
                            if y is None:continue
                            for level,s in [('A',strata[:2]),('B',strata)]:
                                v=g[(feature,endpoint,level,s)][x]; v[0]+=1;v[1]+=y
                if ident and kind in ('DQ','CLASSIFIED'): pending.append((ident,(day,kind,top,rear)))
            for (feature,endpoint,level,s),(a,b) in g.items():
                if not a[0] or not b[0]:continue
                w=min(a[0],b[0]);v=stats[(period,feature,endpoint,level)][day]
                v[0]+=w;v[1]+=w*b[1]/b[0];v[2]+=w*a[1]/a[0];v[3]+=1;v[4]+=b[0];v[5]+=a[0]
        # All of today's targets have been measured before seeing today's outcomes.
        for ident,h in pending: hist[ident].append(h)
    rows=[]
    for (period,feature,endpoint,level),days in sorted(stats.items()):
        vs=list(days.values());w=sum(x[0] for x in vs);e=sum(x[1] for x in vs)/w;c=sum(x[2] for x in vs)/w
        diff=e-c;n=len(vs)
        se=math.sqrt(n/(n-1)*sum((x[1]-x[2]-diff*x[0])**2 for x in vs))/w if n>1 else None
        rows.append(dict(period=period,feature=feature,endpoint=endpoint,matching=level,
                         exposed_rate=round(e,6),control_rate=round(c,6),difference_pp=round(100*diff,3),
                         approx_day_cluster_CI_pp=[round(100*(diff-1.96*se),3),round(100*(diff+1.96*se),3)] if se is not None else None,
                         paired_weight=int(w),matched_strata=sum(x[3] for x in vs),exposed_n=sum(x[4] for x in vs),control_n=sum(x[5] for x in vs),days=n))
    out={'method':'Retrospective matched descriptive outcome contrasts (no prediction). A=same race, historical count 3/4/5, prior top3 count 0/1/2+; B=also prior DQ and rear counts 0/1/2+. Within each stratum weight=min(exposed,control). Rear and last2 conditional on classified; DQ conditional on DQ or classified; other/unknown excluded from these contrasts. No outcomes on same day or later in history.',
         'limits':['No causal claim, not an incremental comparison against V4, no untouched holdout, descriptive intervals unadjusted for multiplicity or repeated horses across days.',
                   'Matching B can eliminate variation for repeated or deterministic candidates. Rare or unmatched rows not evidence for no effect.',
                   'Prior histories incomplete; raw trainer opinion is retrospectively archived; original availability not universally proved.',
                   'Other/unknown nonclassifications cannot be treated as DQ or last place.'],
         'totals':{k:dict(v) for k,v in totals.items()},'incident_codes':dict(incidents),'contrasts':rows}
    Path('janus_results.json').write_text(json.dumps(out,indent=2))
    print('TOTALS',json.dumps(out['totals']),flush=True)
    print('INCIDENTS',json.dumps(out['incident_codes']),flush=True)
    for r in rows:
        if r['endpoint'] in ('DQ','rear_quartile_classified') and r['paired_weight']>=100:
            print('CONTRAST',json.dumps(r),flush=True)
if __name__=='__main__':main()
