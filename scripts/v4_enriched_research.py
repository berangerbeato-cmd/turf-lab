"""V4 enrichie experimental research only. Seven information blocks.
All current declarations are archival proxies, not certified universal prestart.
No operational inference, no odds, no recommendations, no new collection.
"""
import gzip,hashlib,json,math,gc,re,unicodedata
from pathlib import Path
from collections import defaultdict,Counter
from itertools import groupby
import numpy as np
from scripts.janus_model_evaluation import rebuild,winner_fit,win_losses
from turf_lab.month_history import identity
from turf_lab.connections import entity
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import apply_context,predict_dq
from turf_lab.pilot import probabilities

BLOCKS={
 'avis_entraineur':['positive','negative','unknown'],
 'proprietaire':['owner_prior_residual','owner_log_known','owner_missing_or_same_trainer'],
 'eleveur':['breeder_prior_residual','breeder_log_known','breeder_missing_or_same_owner_trainer'],
 'engagement':['gain_limit_x_prior_gains','recul_x_prior_gains','gain_limit_x_prior_class','recul_x_prior_class'],
 'allocation_categorie':['log_prize_x_V4','prize_relative_personal','class_relative_personal','category_x_V4'],
 'corde':['hand_specific_residual','hand_history_log','hand_unknown'],
 'incidents':['past_non_dq_incident_rate','past_distance_rate','past_specific_dq_rate','past_incident_known_log']
}
NAMES=sum(BLOCKS.values(),[])
def norm(v):
    return ''.join(c for c in unicodedata.normalize('NFKD',str(v or '').upper()) if not unicodedata.combining(c))
def isnum(v):return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)
def avg(s):return s[0]/s[1] if s[1] else None
def add(s,x):s[0]+=x;s[1]+=1
def shrink(s):return s[0]/(s[1]+20.)
def desc(r):
    c=r.get('course',{});txt=norm(c.get('conditions'))
    hand=norm(c.get('corde'));hand='L' if 'GAUCHE' in hand else 'R' if 'DROITE' in hand else None
    prize=c.get('montantPrix');lp=math.log(prize) if isnum(prize) and prize>0 else None
    m=re.search(r'\bCOURSE\s+([A-G])\b',txt)
    cat=ord(m[1])-ord('D') if m else None
    cap=int(bool(re.search(r"N[’' ]AYANT PAS GAGNE|N[’' ]ONT PAS GAGNE|GAINS? INFERIEUR",txt)))
    recul=int(bool(re.search(r'\bRECUL\b|\bREN(R|D)RE\s+\d+\s*M',txt)))
    return hand,lp,cat,cap,recul

def read_raw(records):
    expected={r['race_id']:r for r in records};raw={}
    for mf in sorted(Path('data').glob('month_*/manifest.json')):
        for f in json.loads(mf.read_text())['partitions']:
            rid=f['race_id']
            if rid not in expected:continue
            b=gzip.decompress(Path(f['file']).read_bytes())
            assert hashlib.sha256(b).hexdigest()==f['sha256']
            r=json.loads(b);src=expected[rid]
            if r['race_id']!=rid or r['date']!=src['date']:raise ValueError('date or ID')
            old={p['numPmu']:(identity(p),p['statut']) for p in src['participants']}
            new={p['numPmu']:(identity(p),p['statut']) for p in r['participants']}
            if old!=new or len(new)!=len(r['participants']):raise ValueError('participant mismatch')
            raw[rid]={'race_id':rid,'date':r['date'],'desc':desc(r),
              'participants':[dict(number=p['numPmu'],horse=identity(p),status=p['statut'],trainer=entity(p.get('entraineur')),owner=entity(p.get('proprietaire')),breeder=entity(p.get('eleveur')),op=norm(p.get('avisEntraineur')),incident=norm(p.get('incident')),rank=p.get('ordreArrivee')) for p in r['participants']]}
    if set(raw)!=set(expected):raise ValueError('missing archive')
    return sorted(raw.values(),key=lambda r:(r['date'],r['race_id']))

def feature_rows(order,raw):
    targets={r['race_id']:r for rows in order.values() for r in rows}
    entities=defaultdict(lambda:[0.,0]);overall=defaultdict(lambda:[0.,0]);byhand=defaultdict(lambda:[0.,0])
    pastprize=defaultdict(lambda:[0.,0]);pastcat=defaultdict(lambda:[0.,0]);incidents=defaultdict(lambda:[0,0,0,0])
    results={};coverage=defaultdict(Counter);rawinc=Counter()
    for day,iterator in groupby(raw,key=lambda r:r['date']):
        batch=list(iterator)
        for r in batch:
            rid=r['race_id']
            if rid not in targets:continue
            hand,lp,cat,cap,recul=r['desc'];by={p['number']:p for p in r['participants']}
            cv=coverage[day[:4]];cv['races']+=1;cv['hand_races']+=hand is not None;cv['prize_races']+=lp is not None;cv['category_races']+=cat is not None;cv['cap_races']+=cap;cv['recul_races']+=recul
            for h in targets[rid]['runners']:
                if h['non_runner']:continue
                p=by[h['number']];horse=p['horse'];assert horse==h['horse_id']
                own=p['owner'];breed=p['breeder'];trainer=p['trainer'];op=p['op']
                # Exact normalized alias only; do not merge ambiguous names.
                # If owner equals trainer, leave its separate signal neutral.
                ownok=own is not None and own!=trainer
                breedok=breed is not None and breed not in (own,trainer)
                a=entities[('owner',own)] if ownok else [0.,0]
                b=entities[('breeder',breed)] if breedok else [0.,0]
                cv['runners']+=1;cv['op_known']+=op in ('POSITIF','NEGATIF','NEUTRE');cv['op_non_neutral']+=op in ('POSITIF','NEGATIF')
                cv['owner_distinct']+=ownok;cv['breeder_distinct']+=breedok;cv['owner_prior']+=a[1]>0;cv['breeder_prior']+=b[1]>0
                hp=avg(pastprize[horse]);hc=avg(pastcat[horse])
                cc=byhand[(horse,hand)] if hand else [0.,0]
                # Shrunk deviation from horse's own historical average, not just track label.
                residual=(cc[0]-cc[1]*shrink(overall[horse]))/(cc[1]+10)
                z=incidents[horse];den=z[3]+10
                gains=h['features'][43];klass=h['features'][44]
                g=float(gains or 0);k=float(klass or 0)
                x=[int(op=='POSITIF'),int(op=='NEGATIF'),int(op not in ('POSITIF','NEGATIF','NEUTRE')),
                    shrink(a),math.log1p(a[1]),int(not ownok),shrink(b),math.log1p(b[1]),int(not breedok),
                    cap*g,recul*g,cap*k,recul*k,
                    0. if lp is None else lp,0. if lp is None or hp is None else lp-hp,
                    0. if cat is None or hc is None else cat-hc,0. if cat is None else cat,
                    residual,math.log1p(cc[1]),int(hand is None),
                    z[0]/den,z[1]/den,z[2]/den,math.log1p(z[3])]
                assert len(x)==len(NAMES)
                results[(rid,h['number'])]=x
        for r in batch:
            hand,lp,cat,_,_=r['desc'];ps=[p for p in r['participants'] if p['status']!='NON_PARTANT'];n=len(ps)
            if n<2:continue
            for p in ps:
                h=p['horse'];inc=p['incident'];k=p['rank'];fault=inc.startswith('DISQUALIFIE') or inc=='DISTANCE'
                if inc:rawinc[inc]+=1
                valid=type(k)==int and 1<=k<=n and not fault
                if lp is not None:add(pastprize[h],lp)
                if cat is not None:add(pastcat[h],cat)
                # Non-DQ explicit distinct incidents observed strictly earlier.
                it=incidents[h]
                if fault or valid or inc:
                    it[0]+=int(bool(inc) and not fault and inc not in ('AUCUN','AUCUN_INCIDENT','NEANT','NON_PARTANT'))
                    it[1]+=int(inc=='DISTANCE')
                    it[2]+=int(inc.startswith('DISQUALIFIE') and inc not in ('DISQUALIFIE','DISQUALIFIE_POUR_ALLURES_IRREGULIERES'))
                    it[3]+=1
                if not (valid or fault):continue
                score=(n-k)/(n-1)-.5 if valid else -.5
                add(overall[h],score)
                if hand:add(byhand[(h,hand)],score)
                if p['owner']:add(entities[('owner',p['owner'])],score)
                if p['breeder']:add(entities[('breeder',p['breeder'])],score)
    return results,{k:dict(v) for k,v in coverage.items()},dict(rawinc)

def matrix(order,features):
    model,lock=frozen();activation,bundle,_=activated();win=model['winner'];res={}
    for split,rows in order.items():
        dq=predict_dq(rows,bundle['disqualification']);x=[];v=[];y=[];d=[];sizes=[]
        for r in rows:
            hs=[h for h in r['runners'] if not h['non_runner']]
            if any(len(h['features'])!=47 for h in hs):raise ValueError('width')
            p=probabilities(r,win['model']);z={h['number']:max(1e-15,p[h['number']])**(1/win['temperature']) for h in hs}
            norm0=sum(z.values());z={n:t/norm0 for n,t in z.items()}
            z,_=apply_context(z,r['venue'],r['start_type'],r['distance_m'],bundle['race_context'])
            z=residual_dq(z,dq[r['race_id']],activation['coefficient'])
            sizes.append(len(hs))
            for h in hs:
                v0=math.log(max(1e-15,z[h['number']])*len(hs));v.append(v0)
                a=list(features[(r['race_id'],h['number'])]);a[13]*=v0;a[16]*=v0;x.append(a)
                y.append(int(h['won']));d.append(r['date'])
        res[split]=dict(X=np.array(x),V=np.array(v),Y=np.array(y),D=np.array(d),S=np.array(sizes))
        print('MATRIX',split,len(sizes),len(y),flush=True)
    return res

def subset(d,mask):
    starts=np.r_[0,np.cumsum(d['S'])[:-1]]
    assert np.all(np.repeat(mask[starts],d['S'])==mask)
    return {**{k:d[k][mask] for k in ('V','X','Y','D')},'S':d['S'][mask[starts]]}

def ci(delta,days):
    groups=defaultdict(list)
    for day,v in zip(days,delta):groups[day].append(v)
    u=np.array([sum(v)-len(v)*delta.mean() for v in groups.values()])
    se=np.sqrt(len(u)/(len(u)-1)*np.sum(u**2))/len(delta)
    return [float(delta.mean()-1.96*se),float(delta.mean()+1.96*se)]

def main():
    order,records,_=rebuild();raw=read_raw(records);del records;gc.collect()
    features,coverage,inc=feature_rows(order,raw);del raw;gc.collect()
    m=matrix(order,features);del order,features;gc.collect()
    va=m['validation'];fit=subset(va,va['D']<'2025-07-01');val=subset(va,va['D']>='2025-07-01');test=m['test']
    mu=fit['X'].mean(axis=0);sd=np.maximum(.01,fit['X'].std(axis=0))
    def design(d,blocks):
        idx=[NAMES.index(n) for b in blocks for n in BLOCKS[b]]
        return np.c_[d['V'],((d['X']-mu)/sd)[:,idx]]
    candidates={'V4':[],**{k:[k] for k in BLOCKS},'all_blocks':list(BLOCKS)}
    weights={k:winner_fit(design(fit,b),fit['Y'],fit['S'],ridge=.01) for k,b in candidates.items()}
    def losses(d,k):return win_losses(design(d,candidates[k]),weights[k],d['Y'],d['S'])
    def evaluate(d):
        starts=np.r_[0,np.cumsum(d['S'])[:-1]];days=d['D'][starts];base=losses(d,'V4');out={}
        for k in candidates:
            l=losses(d,k)
            out[k]={'log_loss':float(l.mean()),'relative_gain':float(1-l.mean()/base.mean()),'delta_ci':ci(l-base,days)}
        return out
    # Screening criterion predeclared, before 2026 test. No test-based selection.
    validation=evaluate(val)
    selected=[k for k in BLOCKS if validation[k]['relative_gain']>=.001 and validation[k]['delta_ci'][1]<0]
    # Separate trainer-only variant retained regardless of gate for requested sensitivity.
    candidates['selected_blocks']=selected
    weights['selected_blocks']=winner_fit(design(fit,selected),fit['Y'],fit['S'],ridge=.01)
    validation=evaluate(val);testing=evaluate(test)
    out={'status':'OFFLINE_RESEARCH_NOT_PRODUCTION','feature_names':NAMES,'blocks':BLOCKS,
      'dates':{'fit':'2025 H1','screen':'2025 H2','test_reused':'2026 Jan-Sep'},
      'races':{'fit':len(fit['S']),'validation':len(val['S']),'test':len(test['S'])},
      'coverage':coverage,'incident_categories':inc,'validation':validation,'test':testing,'selected_blocks':selected,
      'selection_rule':'>=0.1% validation log-loss improvement vs equally recalibrated V4 and upper day-cluster CI <0, before test. Exploratory multiple comparisons; no promotion.',
      'candidate_model':{'base':'frozen V4 47 sport score','variant_blocks':candidates,'weights':{k:v.tolist() for k,v in weights.items()},'mean':mu.tolist(),'scale':sd.tolist(),'ridge':.01},
      'limitations':['Archived declarations and conditions not universally proven prestart; no current result used for history. Owner/breeder normalized exact strings only, current identities may differ in archives; duplicate exact names suppressed; prior results are descriptive not causal.', 'Allocation amount units not asserted; class from text A-G; engagement two explicit text patterns only, not comprehensive parser. No current career gains used. Common race fields interact with historical runner-specific inputs.', 'Incidents historical only; generic DQ already in V4, counts and categories may overlap; block tested against frozen reference. Corde not physical slot. All history strictly before date.', '2026 reused historical cohort; confidence intervals approximate day clustering, no multiple test correction. No new collection, prospective validation, market inputs, wagering recommendations or changes to V3/V4.']}
    Path('v4_enriched_research.json').write_text(json.dumps(out,indent=2));print(json.dumps(out,indent=2),flush=True)
if __name__=='__main__':main()
