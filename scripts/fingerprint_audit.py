"""FINGERPRINT: preregistered retrospective numeric structure audit, no forecasts."""
import gzip, hashlib, json, re
from collections import Counter, defaultdict
from pathlib import Path
from datetime import date
import numpy as np

B=499
SEED=42612014
def read():
    seen=set(); excluded=Counter(); rows=[]
    def add(r):
        if r['race_id'] in seen or r.get('country')!='FRA' or str(r.get('course',{}).get('specialite','')).upper() not in ('ATTELE','TROT_ATTELE'):return
        seen.add(r['race_id'])
        p=[p for p in r.get('participants',[]) if p.get('statut')!='NON_PARTANT']
        ns=[p0.get('numPmu') for p0 in p]
        if len(ns)<5 or any(type(n)!=int or n<1 for n in ns) or len(set(ns))!=len(ns):
            excluded['invalid_field']+=1;return
        ranks=defaultdict(list)
        for q in p:
            k=q.get('ordreArrivee'); inc=str(q.get('incident') or '').upper()
            if type(k)==int and 1<=k<=3 and not (inc.startswith('DISQUALIFIE') or inc=='DISTANCE'):
                ranks[k].append(q['numPmu'])
        if any(len(ranks[k])!=1 for k in (1,2,3)):
            excluded['incomplete_top3']+=1;return
        m=re.fullmatch(r'(\d{4}-\d{2}-\d{2})_R(\d+)C(\d+)',r['race_id'])
        if not m or m[1]!=r['date']:
            excluded['invalid_meeting_id']+=1;return
        d,meeting,course=m[1],int(m[2]),int(m[3]); ns=tuple(sorted(ns))
        mode=str(r.get('start_type') or 'UNKNOWN').upper()
        rows.append((d,meeting,course,mode,ns,tuple(ns.index(ranks[k][0]) for k in (1,2,3))))
    for mf in sorted(Path('data').glob('month_*/manifest.json')):
        for f in json.loads(mf.read_text())['partitions']:
            raw=gzip.decompress(Path(f['file']).read_bytes())
            assert hashlib.sha256(raw).hexdigest()==f['sha256']
            r=json.loads(raw);assert r['race_id']==f['race_id'];add(r)
    for path in sorted(Path('data/history_updates').glob('*.json.gz')):
        for r in json.loads(gzip.decompress(path.read_bytes())).get('records',[]):add(r)
    return sorted(rows),dict(excluded)

def entropy(count):
    p=count[count>0]/sum(count);return float(-sum(p*np.log2(p)))

def lz(s):
    # LZ78 parsing: number of distinct newly encountered phrases
    words=set();phrase=''
    for x in s:
        phrase+=str(int(x))
        if phrase not in words:words.add(phrase);phrase=''
    return len(words)

def holm(p):
    out={}; m=len(p); prev=0
    for i,k in enumerate(sorted(p,key=p.get)):
        prev=max(prev,min(1,(m-i)*p[k]));out[k]=prev
    return out

def analyze(rows,seed):
    rng=np.random.default_rng(seed)
    n=np.array([len(r[4]) for r in rows]); actual=np.array([r[5] for r in rows])
    days=np.array([date.fromisoformat(r[0]).toordinal() for r in rows]);day=days-days.min()
    day_n=np.bincount(day); observed_days=day_n>0
    pairs=np.array([(i-1,i) for i in range(1,len(rows)) if rows[i][:2]==rows[i-1][:2] and rows[i][2]==rows[i-1][2]+1],dtype=int).reshape(-1,2)
    if len(pairs)<20:raise ValueError('insufficient consecutive meeting pairs')
    a,b=pairs.T
    groups=defaultdict(list)
    for i,r in enumerate(rows):
        # Quarter, actual label set and declared start type. Full outcome vectors permute together.
        month=int(r[0][5:7]);groups[(r[0][:4],(month-1)//3,r[3],r[4])].append(i)
    movable=[np.array(g) for g in groups.values() if len(g)>=2]
    base=np.arange(len(rows))
    def metrics(x):
        z=(x+.5)/n[:,None]; w=z[:,0]; bins=np.minimum(7,(w*8).astype(int))
        cnt=np.bincount(bins,minlength=8)
        A=np.minimum(3,(w[a]*4).astype(int)); C=np.minimum(3,(w[b]*4).astype(int))
        joint=np.bincount(A*4+C,minlength=16).reshape(4,4)
        daily=np.bincount(day,w-.5,minlength=len(day_n))/np.maximum(day_n,1)
        signal=np.where(observed_days,daily-daily[observed_days].mean(),0.)
        power=abs(np.fft.rfft(signal))**2;power[0]=0
        # periods 2 to 60 days, maximum share of frequency band
        freq=np.fft.rfftfreq(len(signal)); band=power[(freq>=1/60)&(freq<=.5)]
        return {
            'zipf_concentration':float(np.sort(cnt)[-2:].sum()/len(w)),
            'entropy_bits':entropy(cnt),
            'top3_span':float(np.mean(z.max(axis=1)-z.min(axis=1))),
            'top3_inversions':float(np.mean((x[:,0]>x[:,1]).astype(int)+(x[:,0]>x[:,2])+(x[:,1]>x[:,2]))),
            'meeting_autocorrelation':float(np.corrcoef(w[a],w[b])[0,1]),
            'meeting_mutual_information_bits':entropy(joint.sum(axis=0))+entropy(joint.sum(axis=1))-entropy(joint.ravel()),
            'calendar_spectral_peak_share':float(band.max()/max(band.sum(),1e-12)),
            'daily_LZ78_phrases':float(lz(daily[observed_days]>=0)),
        }
    obs=metrics(actual); uniform=defaultdict(list); empirical=defaultdict(list)
    dynamic=['meeting_autocorrelation','meeting_mutual_information_bits','calendar_spectral_peak_share','daily_LZ78_phrases']
    for _ in range(B):
        # Draw three distinct ordinal positions uniformly without replacement.
        u=rng.integers(n);v=rng.integers(n-1);v+=v>=u
        t=rng.integers(n-2);lo=np.minimum(u,v);hi=np.maximum(u,v)
        t+=t>=lo;t+=t>=hi
        for k,value in metrics(np.column_stack([u,v,t])).items():uniform[k].append(value)
        ix=base.copy()
        for g in movable:ix[g]=rng.permutation(g)
        for k,value in metrics(actual[ix]).items():
            if k in dynamic:empirical[k].append(value)
    def summarize(sim):
        result={};p={}
        for k,vals in sim.items():
            vals=np.array(vals);center=float(vals.mean())
            # Two-sided conservative permutation tail.
            p[k]=min(1.,2*min((1+sum(vals<=obs[k]))/(B+1),(1+sum(vals>=obs[k]))/(B+1)))
            result[k]={'observed':obs[k],'null_mean':center,'delta':obs[k]-center,'null_95':[float(q) for q in np.quantile(vals,[.025,.975])],'p':p[k]}
        for k,h in holm(p).items():result[k]['p_holm']=h
        return result
    return {'races':len(rows),'first_date':rows[0][0],'last_date':rows[-1][0],'days':int(observed_days.sum()),'consecutive_meeting_pairs':len(pairs),'strata':len(groups),'movable_races':sum(map(len,movable)),'uniform_reference':summarize(uniform),'empirical_permutation_reference':summarize(empirical)}

def main():
    rows,excluded=read()
    # Split by date, never within a day; cut points based only on sample size.
    dates=[r[0] for r in rows];d1=dates[int(.6*len(rows))];d2=dates[int(.8*len(rows))]
    samples=[[r for r in rows if r[0]<d1],[r for r in rows if d1<=r[0]<d2],[r for r in rows if r[0]>=d2]]
    out={'protocol':'8 uniform tests + 4 stricter temporal tests per split; two-sided Monte Carlo tails, Holm within each reference, same-sign Holm < .05 in all three splits for replication. Frequency concentration is a Zipf-inspired statistic, not a power-law fit. Ordinal labels within actual active sets, not physical starting positions. LZ78 on signs of daily mean centered ordinal position. Spectrum measured in calendar days; missing days fixed to zero after centering. No horse attributes, prospective forecast or model alteration.','permutations_per_reference_per_split':B,'seed':SEED,'excluded':excluded,'total':len(rows),'splits':{}}
    for i,(name,s) in enumerate(zip(['discovery','validation','confirmation'],samples)):
        out['splits'][name]=analyze(s,SEED+i)
        print(name,len(s),flush=True)
    rep={}
    for ref in ('uniform_reference','empirical_permutation_reference'):
        a=[s[ref] for s in out['splits'].values()]
        rep[ref]=[k for k in a[0] if all(r[k]['p_holm']<.05 for r in a) and all(np.sign(r[k]['delta'])==np.sign(a[0][k]['delta']) for r in a)]
    out['replicated']=rep
    Path('fingerprint_results.json').write_text(json.dumps(out,indent=2))
    print(json.dumps(out,indent=2),flush=True)
if __name__=='__main__':main()
