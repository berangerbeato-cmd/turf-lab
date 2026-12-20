"""Offline paired test, one shared confidence score, no live outputs."""
from scripts.full50_trees import pack,hits,load,split,f,read,np,lgb,Path,json,gc
from catboost import CatBoostRanker,CatBoostClassifier,Pool
from scipy.stats import binomtest
from scripts.train_v4_full import matrix_for

OUT=Path('combined')
KEYS=['4O','4D','5O','5D']
LEVELS=[10,20,30,50]

def pool(data,k,order):
    x,g,y,_=data
    v=np.zeros(len(x),dtype=np.int32)
    v[(g.cumsum()-g)[:,None]+y[:,:k]]=np.arange(k,0,-1) if order else 1
    return Pool(x,label=v,group_id=np.repeat(np.arange(len(g)),g) if order else None,thread_count=2)

def train(a,b,key):
    k=int(key[0]); order=key.endswith('O')
    cls=CatBoostRanker if order else CatBoostClassifier
    m=cls(loss_function='PairLogit' if order else 'Logloss',iterations=450,depth=6,
          learning_rate=.065,l2_leaf_reg=6,random_seed=20261220,thread_count=2,
          allow_writing_files=False,verbose=False)
    m.fit(pool(a,k,order),eval_set=pool(b,k,order),early_stopping_rounds=40,use_best_model=True)
    m.save_model(str(OUT/(key+'.cbm')))
    print('FIT',key,m.tree_count_)
    return m

def base_order(r,base):
    x=matrix_for(r,np.asarray(base['mean']),np.asarray(base['scale']))
    z=np.asarray(base['coefficients'])@x.T
    result=[]
    for j in range(len(x)):
        result.append(max((h for h in range(len(x)) if h not in result),key=lambda h:z[min(j,4),h]))
    return np.array(result)

def predict(data,models,base):
    x,g,_,races=data
    original=[base_order(r,base) for r in races]
    design=[1./g]
    out={}
    for key,(cat,light) in models.items():
        k=int(key[0])
        c=cat.predict(x,thread_count=2) if key.endswith('O') else cat.predict(x,prediction_type='RawFormulaVal',thread_count=2)
        l=light.predict(x,raw_score=True,num_threads=2)
        assert np.isfinite(c).all() and np.isfinite(l).all()
        features=[];preds=[]
        for full,u,v in zip(original,np.split(l,g.cumsum()[:-1]),np.split(c,g.cumsum()[:-1]),strict=True):
            ranks=np.stack([full,np.argsort(-u,kind='stable'),np.argsort(-v,kind='stable')])
            # Equal-weight reciprocal rank fusion. No finish data used.
            score=(1./(3.+np.argsort(ranks,axis=1))).mean(axis=0)
            seq=np.argsort(-score,kind='stable')
            preds.append(np.vstack([ranks[:,:k],seq[:k]]))
            agree=np.mean([len(set(a[:k])&set(seq[:k]))/k for a in ranks])
            margin=score[seq[k-1]]-(score[seq[k]] if len(seq)>k else 0.)
            features.append([agree,margin,np.mean(ranks[:,:k]==seq[:k]),np.std(u),np.std(v)])
        out[key]=np.asarray(preds)
        design.extend(np.asarray(features).T)
    return out,np.stack(design,axis=1)

def confidence(data,models,base):
    preds,x=predict(data,models,base)
    labels=[]
    for key,p in preds.items():
        k=int(key[0]);y=data[2][:,:k]
        a=p[:,3]
        labels.append((a==y).mean(axis=1) if key.endswith('O') else
                      np.array([len(set(s)&set(t))/k for s,t in zip(a,y)]))
    target=np.mean(labels,axis=0)
    mu=x.mean(axis=0);sd=x.std(axis=0).clip(1e-8)
    z=(x-mu)/sd
    w=np.linalg.solve(z.T@z+100*np.eye(z.shape[1]),z.T@(target-target.mean()))
    return dict(mean=mu.tolist(),sd=sd.tolist(),weights=w.tolist(),intercept=float(target.mean()),
                cutoffs={str(i):float(np.quantile(z@w+target.mean(),1-i/100)) for i in LEVELS})

def main():
    OUT.mkdir(exist_ok=True)
    rows,records,_=load('Full50')
    truth={r['race_id']:f.finish(r['participants']) for r in records}
    a,b,c,d=split(rows)
    tr=pack(a+b,truth);val=pack(c,truth)
    del rows,records,a,b,c
    gc.collect()
    root=Path('models/v4_full50_research')
    assert f.sha(root/'ranking.json')==read(root/'frozen.json')['model_hashes']['ranking.json']
    base=read(root/'ranking.json')
    models={}
    for key in KEYS:
        path=Path('tree_models')/(key+'.txt')
        assert f.sha(path)==read('tree_models/frozen.json')['models'][key]['sha256']
        models[key]=(train(tr,val,key),lgb.Booster(model_file=str(path)))
        (OUT/path.name).write_bytes(path.read_bytes())
    (OUT/'ranking.json').write_bytes((root/'ranking.json').read_bytes())
    conf=confidence(val,models,base)
    lock=dict(train=len(tr[1]),val=len(val[1]),confidence=conf,hashes={p.name:f.sha(p) for p in OUT.iterdir()})
    (OUT/'frozen.json').write_text(json.dumps(lock,indent=2,allow_nan=False))
    print('FROZEN',len(tr[1]),len(val[1]))
    del tr,val
    gc.collect()
    test=pack(d,truth)
    g,y=test[1:3]
    assert len(g)==4574
    pred,x=predict(test,models,base)
    s=((x-conf['mean'])/conf['sd'])@conf['weights']+conf['intercept']
    assert np.isfinite(s).all()
    result={};flags=[]
    for key,p in pred.items():
        k=int(key[0])
        ok=np.stack([hits(p[:,i],y,k,key.endswith('O')) for i in range(4)],axis=1)
        counts=ok.sum(axis=0).tolist()
        assert counts[:2]=={'4O':[20,19],'4D':[152,159],'5O':[8,3],'5D':[116,126]}[key]
        flags.append(ok)
        result[key]=dict(counts=counts)
        for i in (2,3):
            plus=int((ok[:,i]&~ok[:,0]).sum());minus=int((~ok[:,i]&ok[:,0]).sum())
            result[key][str(i)]=[plus,minus,binomtest(plus,plus+minus).pvalue if plus+minus else 1.]
    flags=np.stack(flags,axis=1)
    def summary(ix):
        return [len(ix),round(float(g[ix].mean()),2),flags[ix].sum(axis=0).tolist()]
    slices={str(i):summary(np.argsort(-s,kind='stable')[:round(len(g)*i/100)]) for i in LEVELS}
    fixed={i:summary(np.flatnonzero(s>=t)) for i,t in conf['cutoffs'].items()}
    small={str(i):summary(np.lexsort((np.random.default_rng(42).random(len(g)),g))[:round(len(g)*i/100)]) for i in LEVELS}
    for label,obj in [('GLOBAL',result),('SLICES',slices),('FIXED',fixed),('SMALL',small)]:
        print(label,json.dumps(obj))
    (OUT/'report.json').write_text(json.dumps(dict(keys=KEYS,models=['Full50','LightGBM','CatBoost','fusion'],
        overall=result,retrospective=slices,fixed_2025_thresholds=fixed,fewest_starters=small),indent=2))

if __name__=='__main__':
    main()
