"""Research-only learning curves on a frozen historical feature archive; no production forecasts."""
import argparse,hashlib,gzip,json
from pathlib import Path
import numpy as np
from scipy.optimize import minimize,minimize_scalar
from scipy.special import logsumexp
from sklearn.ensemble import HistGradientBoostingClassifier
from collections import Counter
p=argparse.ArgumentParser();p.add_argument('--data',default='reports/full_history/datasets/test.jsonl.gz');p.add_argument('--output',default='/tmp/horizon_01_results.json');p.add_argument('--full',action='store_true');args=p.parse_args()
sources=[(args.data,'5ecb75c8661ded0b77da38347413b1482384d28d33bf26167c8d16e469bd852a')]
if args.full:
 sources=[('reports/full_history/datasets/train.jsonl.gz','4167c8ea32eec3466c041965be8541076bcf682baa01d1c6bdd0b18540a801dd'),('reports/full_history/datasets/validation.jsonl.gz','093aeb9b156698cab6a507812e63424514feaa841d8c78d63baf4526c60ab9f5')]+sources
for file,digest in sources:assert hashlib.sha256(Path(file).read_bytes()).hexdigest()==digest,file
rows=sorted([json.loads(l) for file,digest in sources for l in gzip.open(file,'rt')],key=lambda r:(r['date'],r['race_id']))
assert len({r['race_id'] for r in rows})==len(rows)
groups=[]
for r in rows:
 a=[x for x in r['runners'] if not x['non_runner']]
 if len(a)<2 or sum(x['won'] for x in a)!=1:continue
 X=np.array([[np.nan if v is None else v for v in x['features']] for x in a],float)
 assert X.shape[1]==38
 groups.append((r['date'],r['race_id'],X,np.array([x['won'] for x in a])))
train_end,validation_end=('2025-01-01','2026-01-01') if args.full else ('2026-06-01','2026-07-01')
tr=[g for g in groups if g[0]<train_end];va=[g for g in groups if train_end<=g[0]<validation_end];te=[g for g in groups if g[0]>=validation_end]
print('races/participants',[(len(s),sum(len(g[3]) for g in s)) for s in (tr,va,te)],'excluded',len(rows)-len(groups),flush=True)
days=np.array([g[0] for g in te]);u=np.unique(days)
rng=np.random.default_rng(42)
dayidx={d:np.flatnonzero(days==d) for d in u}
boot=[np.concatenate([dayidx[d] for d in rng.choice(u,len(u),replace=True)]) for _ in range(2000)]
def packed(gs,cols):
 return np.concatenate([g[2][:,cols] for g in gs]),np.concatenate([g[3] for g in gs]),np.array([len(g[3]) for g in gs])
def start(n):return np.r_[0,np.cumsum(n)[:-1]]
def logp(z,n):
 st=start(n);mx=np.maximum.reduceat(z,st);zz=z-np.repeat(mx,n);den=np.add.reduceat(np.exp(zz),st);return zz-np.repeat(np.log(den),n)
def perloss(z,y,n):return -np.add.reduceat(y*logp(z,n),start(n))
def evaluate(z,y,n):
 lp=logp(z,n);pr=np.exp(lp);brier=np.add.reduceat((pr-y)**2,start(n));hits=[]
 for ix,k in zip(start(n),n):hits.append(y[ix+np.argmax(z[ix:ix+k])])
 return {'logloss':float(perloss(z,y,n).mean()),'brier':float(brier.mean()),'top1':float(np.mean(hits))}
def fit(ds,cols,kind):
 X,y,n=packed(ds,cols);v,vy,vn=packed(va,cols);t,ty,tn=packed(te,cols)
 if kind=='linear':
  mean=np.nanmean(X,axis=0);sd=np.nanstd(X,axis=0);mean=np.nan_to_num(mean,nan=0);sd=np.where(np.isfinite(sd)&(sd>1e-6),sd,1)
  def tf(m):
   miss=~np.isfinite(m);std=np.clip(np.where(miss,0,(m-mean)/sd),-10,10)
   return np.concatenate([std,miss],axis=1)
  X,v,t=map(tf,(X,v,t))
  def f(w):
   z=X@w;lp=logp(z,n);q=np.exp(lp);return (-y@lp/len(n)+.002*(w@w)/2, X.T@(q-y)/len(n)+.002*w)
  sol=minimize(f,np.zeros(X.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':250,'ftol':1e-10})
  assert sol.success,sol.message
  vz,tz=v@sol.x,t@sol.x
 else:
  X,v,t=[np.where(np.isfinite(m),m,np.nan) for m in (X,v,t)]
  m=HistGradientBoostingClassifier(max_iter=100,max_leaf_nodes=15,min_samples_leaf=40,learning_rate=.07,l2_regularization=1,early_stopping=False,random_state=42).fit(X,y)
  vz,tz=m.decision_function(v),m.decision_function(t)
 # Chronological validation only, same for all models; no assessment fitting.
 a=minimize_scalar(lambda scale:perloss(vz*scale,vy,vn).mean(),bounds=(.05,3),method='bounded').x
 tz=tz*a
 return evaluate(tz,ty,tn),perloss(tz,ty,tn),float(a)
def ci(diff):
 return [float(diff.mean()),*np.quantile([diff[i].mean() for i in boot],[.025,.975]).tolist()]
cols=np.arange(38);_,ty,tn=packed(te,cols);nul=evaluate(np.zeros(len(ty)),ty,tn);print('uniform',nul,flush=True)
full={};curves={};losses={}
for kind in ['linear','tree']:
 curves[kind]={};losses[kind]={}
 for frac in [.125,.25,.5,1.]:
  fits=[]
  for seed in ([42,43,44] if frac<1 else [42]):
   idx=np.random.default_rng(seed).permutation(len(tr))[:max(1,int(len(tr)*frac))]
   sample=[tr[i] for i in sorted(idx)]
   fits.append(fit(sample,cols,kind))
  avg={k:float(np.mean([f[0][k] for f in fits])) for k in fits[0][0]}
  curves[kind][str(frac)]={'train_races':len(sample),'metrics':avg,'logloss_per_seed':[f[0]['logloss'] for f in fits]}
  losses[kind][str(frac)]=np.mean([f[1] for f in fits],axis=0)
  print(kind,frac,curves[kind][str(frac)],flush=True)
 full[kind]=losses[kind]['1.0']
blocks={'form':list(range(0,5)),'opposition_dq':list(range(5,9)),'driver':list(range(9,13)),'trainer':list(range(13,17)),'equipment':list(range(17,29)),'age_sex':list(range(29,34)),'tandem':list(range(34,38))}
ablation={}
for name,indices in blocks.items():
 use=np.array([i for i in cols if i not in indices]);m,l,scale=fit(tr,use,'linear')
 ablation[name]={'test':m,'difference_logloss_vs_full':ci(l-full['linear'])};print('omit',name,ablation[name],flush=True)
for nm,use in [('form_only',np.arange(5)),('form_opposition',np.arange(9))]:
 m,l,scale=fit(tr,use,'linear');ablation[nm]={'test':m,'difference_logloss_vs_full':ci(l-full['linear'])};print(nm,ablation[nm],flush=True)
out={'sources':dict(sources),'mode':'full' if args.full else 'pilot','cutoffs':[train_end,validation_end],'split_races':[len(s) for s in (tr,va,te)],'split_participants':[sum(len(g[3]) for g in s) for s in (tr,va,te)],'uniform':nul,'learning_curves':curves,'tree_minus_linear_full_ci':ci(full['tree']-full['linear']),'full_minus_half_ci':{k:ci(full[k]-losses[k]['0.5']) for k in full},'ablation':ablation,'caveats':['Prior historical archive, not prospective fresh holdout','Fixed model and feature families; not an information-theoretic upper bound','Chronological calibration on validation only; repeated training fractions sample whole races within the training period','Results classify archived winners only; no raw historical sources or current/future predictions. Exploratory multiple comparisons, nominal intervals.']}
Path(args.output).write_text(json.dumps(out,indent=2))
print('COMPARISON',out['tree_minus_linear_full_ci'],out['full_minus_half_ci'],flush=True)
