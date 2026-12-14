"""FINGERPRINT follow-up: conditional within-arrival structure, retrospective only.
Post-hoc control of two replicated static statistics. Pair comparable races randomly
once, preserve the two-race label multiset separately at each rank, enumerate all
eight swap patterns and sample uniformly among patterns with distinct labels.
"""
import json
from pathlib import Path
from collections import defaultdict
import numpy as np
from fingerprint_audit import read,holm
B=499
def analyze(rows,seed):
    rng=np.random.default_rng(seed);groups=defaultdict(list)
    x=np.array([r[5] for r in rows]);n=np.array([len(r[4]) for r in rows])
    for i,r in enumerate(rows):
        groups[(r[0][:4],(int(r[0][5:7])-1)//3,r[3],r[4])].append(i)
    pairs=[]
    for g in groups.values():
        idx=rng.permutation(g);pairs.extend(zip(idx[::2],idx[1::2]))
    a,b=np.array(pairs).T
    # Pair outcomes: 8 possible swaps at individual rank, preserving distinct labels.
    bits=((np.arange(8)[:,None]>>np.arange(3))&1).astype(bool)
    u=np.where(bits[None,:,:],x[b,None,:],x[a,None,:])
    v=np.where(bits[None,:,:],x[a,None,:],x[b,None,:])
    def valid(l):return (l[:,:,0]!=l[:,:,1])&(l[:,:,0]!=l[:,:,2])&(l[:,:,1]!=l[:,:,2])
    ok=valid(u)&valid(v)
    def measures(y,N):
        return np.stack([(y.max(axis=-1)-y.min(axis=-1))/N,
        (y[...,0]>y[...,1]).astype(int)+(y[...,0]>y[...,2])+(y[...,1]>y[...,2])],axis=-1)
    original=measures(x,n);obs=original.mean(axis=0)
    choice=measures(u,n[a,None])+measures(v,n[b,None])
    constant=original.sum(axis=0)-choice[:,0,:].sum(axis=0)
    sims=[]
    for _ in range(B):
        # uniform among distinct valid swap patterns for each independent pair
        ix=np.argmax(np.where(ok,rng.random(ok.shape),-1),axis=1)
        sims.append((constant+choice[np.arange(len(a)),ix,:].sum(axis=0))/len(rows))
    sims=np.array(sims);out={};p={}
    for i,k in enumerate(['top3_span','top3_inversions']):
        vals=sims[:,i];p[k]=min(1.,2*min((1+sum(vals<=obs[i]))/(B+1),(1+sum(vals>=obs[i]))/(B+1)))
        out[k]={'observed':float(obs[i]),'null_mean':float(vals.mean()),'delta':float(obs[i]-vals.mean()),'null_95':list(map(float,np.quantile(vals,[.025,.975]))),'p':p[k]}
    for k,h in holm(p).items():out[k]['p_holm']=h
    return {'races':len(rows),'paired_races':2*len(a),'pairs_with_partial_swaps':int(sum(ok.sum(axis=1)>2)),'metrics':out}
def main():
    rows,excluded=read();d1=rows[int(.6*len(rows))][0];d2=rows[int(.8*len(rows))][0]
    samples=[[r for r in rows if r[0]<d1],[r for r in rows if d1<=r[0]<d2],[r for r in rows if r[0]>=d2]]
    result={'method':'Post-hoc conditional static structure audit. Random fixed pairs by quarter, mode and exact active field. Preserve each rank marginal within each pair. Enumerate valid swaps. Two-sided permutation p and Holm across two metrics. Same previously examined splits, not fresh test data; no forecasts or comparison to V4.','splits':{}}
    for i,(name,s) in enumerate(zip(['discovery','validation','confirmation'],samples)):
        result['splits'][name]=analyze(s,42612015+i)
    Path('fingerprint_static_results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':main()
