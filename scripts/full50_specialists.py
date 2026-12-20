"""Specialize the frozen Full50 stage logits for exact sequences or sets."""
import json, sys, itertools
from functools import lru_cache
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scipy.special import softmax
from scipy.stats import binomtest

@lru_cache(None)
def links(n,t):
    # For every t-set, enumerate its possible last entrants and previous sets.
    prev={s:i for i,s in enumerate(itertools.combinations(range(n),t-1))}
    sets=list(itertools.combinations(range(n),t))
    parent=np.array([[prev[s[:i]+s[i+1:]] for i in range(t)] for s in sets])
    return np.array(sets),parent,np.array(list(prev),dtype=int)

def step(p,n,t):
    last,par,prev=links(n,t)
    den=1.-p[:,prev].sum(axis=2)
    assert np.min(den)>0
    return p[:,last]/den[:,par],par,last

def mass(p,k,ordered):
    # Labels placed first for scoring only. Other entrants stay in denominators.
    a=np.ones((len(p),1))
    for j in range(k):
        q=p[:,j]
        if ordered:
            a[:,0]*=q[:,j]/(1.-q[:,:j].sum(axis=1))
        else:
            edge,par,_=step(q,k,j+1)
            a=(a[:,par]*edge).sum(axis=2)
    return a[:,0]

def best(p,k,ordered):
    n=p.shape[2]
    a=np.ones((len(p),1))
    path=[]
    for j in range(k):
        edge,par,last=step(p[:,j],n,j+1)
        values=a[:,par]*edge
        if ordered:
            path.append((values.argmax(axis=2),par,last))
            a=values.max(axis=2)
        else:
            a=values.sum(axis=2)
    if not ordered:
        assert np.allclose(a.sum(axis=1),1)
    idx=a.argmax(axis=1)
    if not ordered:
        return last[idx]
    b=np.arange(len(p))
    result=[]
    for choice,par,last in reversed(path):
        c=choice[b,idx]
        result.append(last[idx,c])
        idx=par[idx,c]
    return np.asarray(result[::-1]).T

def check():
    rng=np.random.default_rng(42)
    for k in (4,5):
        p=softmax(rng.normal(size=(2,k,7)),axis=2)
        for ordered in (True,False):
            winners=best(p,k,ordered)
            for i,q in enumerate(p):
                totals={}
                for seq in itertools.permutations(range(7),k):
                    key=seq if ordered else tuple(sorted(seq))
                    v=np.prod([q[j,s]/(1-sum(q[j,h] for h in seq[:j])) for j,s in enumerate(seq)])
                    totals[key]=totals.get(key,0.)+v
                assert tuple(winners[i])==max(totals,key=totals.get)
                assert np.isclose(mass(p,k,ordered)[i],totals[tuple(range(k))])

def logits(x,k,w):
    # Each stage borrows strength from the other positions, with shared curvature.
    z=x[:,:k]
    return np.where(z==-100.,-100.,z*w[:k][None,:,None]+w[k]*x.mean(axis=1,keepdims=True)+w[k+1]*z*np.abs(z))

def fit(train,cal,k,ordered):
    start=np.r_[np.ones(k),0.,0.]
    def loss(x,w):
        p=softmax(logits(x,k,w),axis=2)
        return float(-np.log(mass(p,k,ordered)).mean())
    opt=minimize(lambda w:loss(train,w)+.015*np.sum((w-start)**2),start,
        bounds=[(.4,1.6)]*k+[(-.5,.5),(-.08,.08)],method='L-BFGS-B')
    assert opt.success,opt.message
    def objective(t):
        z=logits(cal,k,opt.x)*t[None,:,None]
        return -np.log(mass(softmax(z,axis=2),k,ordered)).mean()+.025*np.sum((t-1)**2)
    temp=minimize(objective,np.ones(k),bounds=[(.65,1.35)]*k,method='L-BFGS-B')
    assert temp.success,temp.message
    return opt.x,temp.x

def aligned(x,y):
    # Pad outside field with zero mass. Do not use this ordering for prediction.
    out=np.full((len(x),5,max(a.shape[1] for a in x)),-100.)
    for i,(a,label) in enumerate(zip(x,y)):
        ix=list(label)+[h for h in range(a.shape[1]) if h not in label]
        out[i,:,:len(ix)]=a[:,ix]
    return out

def audit(x,y,k,ordered,w,t):
    y=np.asarray(y)[:,:k]
    if not ordered:
        y=np.sort(y,axis=1)
    def hit(a):
        if not ordered:
            a=np.sort(a,axis=1)
        return (a==y).all(axis=1)
    greedy=[]
    for z in x:
        seq=[]
        for row in z[:k]:
            seq.append(max((h for h in range(len(row)) if h not in seq),key=lambda h:row[h]))
        greedy.append(seq)
    base=hit(np.array(greedy))
    result=dict(n=len(x),greedy=int(base.sum()))
    for label,params,scale in [('search',np.r_[np.ones(k),0.,0.],np.ones(k)),('specialist',w,t)]:
        pred=np.empty_like(y)
        sizes=np.array([a.shape[1] for a in x])
        for n in np.unique(sizes):
            ix=np.flatnonzero(sizes==n)
            for i in range(0,len(ix),48):
                ids=ix[i:i+48]
                z=logits(np.stack([x[j] for j in ids]),k,params)*scale[None,:,None]
                pred[ids]=best(softmax(z,axis=2),k,ordered)
        correct=hit(pred)
        pp=softmax(logits(aligned(x,y),k,params)*scale[None,:,None],axis=2)
        ll=float(-np.log(mass(pp,k,ordered)).mean())
        gain=int((correct & ~base).sum())
        lost=int((base & ~correct).sum())
        result[label]=dict(hits=int(correct.sum()),joint_log_loss=ll,gained=gain,lost=lost,
            paired_p=binomtest(gain,gain+lost).pvalue if gain+lost else 1.)
    return result

def main():
    from scripts.retrain_dec20 import load,split,read,f
    from scripts.train_v4_full import matrix_for
    check()
    root=Path('models/v4_full50_research')
    sha=f.sha(root/'ranking.json')
    assert sha==read(root/'frozen.json')['model_hashes']['ranking.json']
    model=read(root/'ranking.json')
    rows,records,_=load('Full50')
    truth={r['race_id']:f.finish(r['participants']) for r in records}
    _,train,cal,test=split(rows)
    def prepare(group):
        x=[];y=[]
        for row in f.add_truth(group,truth):
            matrix=matrix_for(row,np.asarray(model['mean']),np.asarray(model['scale']))
            a=(np.asarray(model['coefficients'])@matrix.T)/np.asarray(model['temperatures'])[:,None]
            x.append(a-a.mean(axis=1,keepdims=True))
            y.append(row['true_top5_index'][:5])
        return x,y
    a=aligned(*prepare(train))
    b=aligned(*prepare(cal))
    versions={}
    out=Path('specialists')
    out.mkdir(exist_ok=True)
    (out/'ranking.json').write_bytes((root/'ranking.json').read_bytes())
    for k in (4,5):
        for ordered in (True,False):
            name='Full50-'+str(k)+('O' if ordered else 'D')
            w,t=fit(a,b,k,ordered)
            versions[name]=(k,ordered,w,t)
            obj=dict(name=name,k=k,ordered=ordered,weights=w.tolist(),inverse_temperatures=t.tolist(),
                base_sha256=sha,fit_2025_Q3=len(a),calibration_2025_Q4=len(b),research_only=True)
            (out/(name+'.json')).write_text(json.dumps(obj,indent=2,allow_nan=False))
            print('FROZEN',json.dumps(obj))
    x,y=prepare(test)
    assert len(x)==4574
    for name,(k,ordered,w,t) in versions.items():
        result=audit(x,y,k,ordered,w,t)
        assert result['greedy']=={'Full50-4O':20,'Full50-4D':152,'Full50-5O':8,'Full50-5D':116}[name]
        (out/(name+'-test.json')).write_text(json.dumps(result,indent=2,allow_nan=False))
        print('RESULT',name,json.dumps(result))

if __name__=='__main__':
    main()
