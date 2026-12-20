"""Frozen Full50 vs direct membership and race-grouped LambdaRank. Offline only."""
import gc,json
from pathlib import Path
import numpy as np
from scipy.stats import binomtest
import lightgbm as lgb
from scripts.retrain_dec20 import load,split,read,f
from scripts.train_stage_ranking_v2 import features

OUT=Path('tree_models')
def pack(rows,truth):
    races=f.add_truth(rows,truth)
    groups=np.array([len(f.active(r)) for r in races],dtype=np.int32)
    x=np.concatenate([features(r) for r in races]).astype(np.float32)
    y=np.array([r['true_top5_index'][:5] for r in races],dtype=int)
    assert x.shape==(groups.sum(),50) and not np.isinf(x).any()
    assert all(len(set(a))==5 and min(a)>=0 and max(a)<n for n,a in zip(groups,y))
    return x,groups,y,races

def dataset(data,k,ordered,ref=None):
    x,g,y,_=data
    labels=np.zeros(len(x),dtype=np.int32)
    idx=(g.cumsum()-g)[:,None]+y[:,:k]
    labels[idx]=np.arange(k,0,-1) if ordered else 1
    assert np.count_nonzero(labels)==len(g)*k
    return lgb.Dataset(x,label=labels,group=g if ordered else None,reference=ref)

def train_model(train,val,k,ordered):
    params=dict(objective='lambdarank' if ordered else 'binary',
                metric='ndcg' if ordered else 'binary_logloss',
                learning_rate=.045,num_leaves=23,min_data_in_leaf=120,
                lambda_l2=5.,feature_fraction=.9,seed=20261220,
                num_threads=2,deterministic=True,force_col_wise=True,verbosity=-1)
    if ordered:
        params.update(eval_at=[k],lambdarank_truncation_level=k+3,label_gain=list(range(k+1)))
    d=dataset(train,k,ordered)
    v=dataset(val,k,ordered,d)
    return lgb.train(params,d,num_boost_round=500,valid_sets=[v],
                     callbacks=[lgb.early_stopping(45,verbose=False)])

def hits(p,y,k,ordered):
    a,b=p[:,:k],y[:,:k]
    if not ordered:
        a,b=np.sort(a,axis=1),np.sort(b,axis=1)
    return (a==b).all(axis=1)

def compare(pred,baseline,y,k,ordered):
    a=hits(pred,y,k,ordered)
    b=hits(baseline,y,k,ordered)
    won=int((a & ~b).sum());lost=int((b & ~a).sum())
    return dict(n=len(a),full50=int(b.sum()),hits=int(a.sum()),gained=won,lost=lost,
                paired_p=binomtest(won,won+lost).pvalue if won+lost else 1.,
                mean_overlap=float(np.mean([len(set(p[:k])&set(t[:k])) for p,t in zip(pred,y)])))

def main():
    OUT.mkdir(exist_ok=True)
    rows,records,_=load('Full50')
    truth={r['race_id']:f.finish(r['participants']) for r in records}
    a,b,c,d=split(rows)
    train=pack(a+b,truth)
    val=pack(c,truth)
    del records,rows,a,b,c
    gc.collect()
    meta=dict(train=len(train[1]),validation=len(val[1]),library=lgb.__version__,
              validation_period='2025-Q4',test_period='2026-Jan-Sep reused',models={})
    for k in (4,5):
        for ordered in (True,False):
            key=str(k)+('O' if ordered else 'D')
            m=train_model(train,val,k,ordered)
            path=OUT/(key+'.txt')
            m.save_model(str(path))
            meta['models'][key]=dict(rounds=m.best_iteration,sha256=f.sha(path))
            print('FIT',key,m.best_iteration)
            del m
    (OUT/'frozen.json').write_text(json.dumps(meta,indent=2))
    print('LOCK',json.dumps(meta))
    del train,val
    gc.collect()
    x,g,y,test=pack(d,truth)
    assert len(g)==4574
    root=Path('models/v4_full50_research')
    assert f.sha(root/'ranking.json')==read(root/'frozen.json')['model_hashes']['ranking.json']
    base=read(root/'ranking.json')
    def original(r):
        nums=[p['number'] for p in f.active(r)]
        return [nums.index(n) for n in f.rank_top5(r,base)]
    baseline=np.array([original(r) for r in test])
    results={}
    for k in (4,5):
        ranks={}
        for tag in ('O','D'):
            key=str(k)+tag
            path=OUT/(key+'.txt')
            assert f.sha(path)==meta['models'][key]['sha256']
            m=lgb.Booster(model_file=str(path))
            scores=m.predict(x,num_threads=2)
            assert np.isfinite(scores).all()
            ranks[tag]=[np.argsort(-z,kind='stable') for z in np.split(scores,g.cumsum()[:-1])]
            pred=np.stack([r[:k] for r in ranks[tag]])
            results[key]=compare(pred,baseline,y,k,tag=='O')
            assert results[key]['full50']=={'4O':20,'4D':152,'5O':8,'5D':116}[key]
        # Secondary diagnostic: restrict the pairwise ordering to the membership selection.
        hybrid=np.array([[h for h in order if h in chosen[:k]] for order,chosen in zip(ranks['O'],ranks['D'])])
        results[str(k)+'hybrid']=compare(hybrid,baseline,y,k,True)
    (OUT/'test.json').write_text(json.dumps(results,indent=2))
    print('TREE_RESULTS',json.dumps(results))

if __name__=='__main__':
    main()
