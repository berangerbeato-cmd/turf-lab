"""Research-only temporal reconstruction of masked historical snapshots; no production inference."""
import argparse,hashlib,gzip,json,collections,itertools
from pathlib import Path
import numpy as np
from datetime import date
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from sklearn.metrics import mean_squared_error
parser=argparse.ArgumentParser()
parser.add_argument("--data",default="reports/full_history/datasets/test.jsonl.gz")
args=parser.parse_args()
assert hashlib.sha256(Path(args.data).read_bytes()).hexdigest()=="5ecb75c8661ded0b77da38347413b1482384d28d33bf26167c8d16e469bd852a", "Snapshot digest mismatch"
rows=sorted([json.loads(l) for l in gzip.open(args.data,'rt')],key=lambda r:(r['date'],r['race_id']))
events=collections.defaultdict(list)
examples=[]
for day,rr in itertools.groupby(rows,key=lambda r:r['date']):
 batch=list(rr);t=date.fromisoformat(day).toordinal()
 for r in batch:
  for p in r['runners']:
   if p['non_runner']:continue
   h=p['horse_id'];f=np.array([np.nan if v is None else v for v in p['features']],np.float32)
   prior=events[h][-5:]
   if len(prior)<2 or not np.isfinite(f[:3]).all():continue
   seq=np.full((5,39),np.nan,np.float32)
   for i,(pt,pf) in enumerate(reversed(prior)):
    assert pt<t
    seq[i,:38]=pf;seq[i,38]=np.log1p(t-pt)
   # Persistence baseline: last observed value per target, fallback training mean later
   persist=np.array([next((a[1][k] for a in reversed(prior) if np.isfinite(a[1][k])),np.nan) for k in range(3)])
   examples.append((day,seq.flatten(),f[:3],persist))
 for r in batch:
  for p in r['runners']:
   if p['non_runner']:continue
   events[p['horse_id']].append((t,np.array([np.nan if v is None else v for v in p['features']],np.float32)))
splits=[[e for e in examples if a<=e[0]<=b] for a,b in [('2026-01-01','2026-04-30'),('2026-05-01','2026-06-30'),('2026-07-01','2026-09-30')]]
print('samples',list(map(len,splits)),flush=True)
X=[np.array([r[1] for r in s]) for s in splits]
Y=[np.array([r[2] for r in s]) for s in splits]
P=[np.array([r[3] for r in s]) for s in splits]
mean=np.nanmean(X[0],axis=0);mean=np.nan_to_num(mean,nan=0)
sd=np.nanstd(X[0],axis=0);sd=np.where(np.isfinite(sd)&(sd>1e-4),sd,1)
def transform(x):
 mask=~np.isfinite(x)
 return np.concatenate([np.clip(np.where(mask,0,(x-mean)/sd),-10,10),mask],axis=1).astype(np.float32)
X=[transform(x) for x in X]
mu=Y[0].mean(axis=0)
models={'average':None,'persistence':None}
ridge=Ridge(alpha=10).fit(X[0],Y[0]);models['ridge']=ridge
nn=MLPRegressor(hidden_layer_sizes=(48,16),activation='relu',solver='adam',alpha=0.005,batch_size=256,max_iter=30,random_state=42,early_stopping=False,learning_rate_init=0.001,tol=1e-5).fit(X[0],Y[0]);models['neural']=nn
print('iterations',nn.n_iter_,'loss',nn.loss_,flush=True)
preds={}
for k,m in models.items():
 pred=[np.broadcast_to(mu,y.shape) if k=='average' else np.where(np.isfinite(p),p,mu) if k=='persistence' else np.clip(m.predict(x),0,1) for x,y,p in zip(X,Y,P)]
 preds[k]=pred
 print(k,[(round(float(np.mean((p-y)**2)),6),np.mean(np.abs(p-y),axis=0).round(5).tolist()) for p,y in zip(pred,Y)],flush=True)
a=((preds['neural'][2]-Y[2])**2).mean(axis=1)-((preds['ridge'][2]-Y[2])**2).mean(axis=1)
dates=np.array([r[0] for r in splits[2]])
u=np.unique(dates)
by={d:a[dates==d] for d in u}
rng=np.random.default_rng(42)
bs=[np.concatenate([by[d] for d in rng.choice(u,len(u),replace=True)]).mean() for _ in range(3000)]
print('neural minus ridge test MSE',float(a.mean()),'CI95-day bootstrap',np.quantile(bs,[.025,.975]),flush=True)
