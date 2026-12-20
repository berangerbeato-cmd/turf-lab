from scripts.full50_fusion import *
from turf_lab.stage_ranking import strengths, unordered, ordered
from scipy.special import expit,logit
from scipy.optimize import minimize
from scripts.train_v4_full import matrix_for
from scripts.full50_specialists import best
def main():
    rows,records,_=load('Full50')
    truth={r['race_id']:f.finish(r['participants']) for r in records}
    _,_,c,d=split(rows)
    folder=Path("bundle")
    conf=read(folder/'frozen.json')['confidence']
    models={}
    for key in KEYS:
        cat=CatBoostRanker() if key.endswith("O") else CatBoostClassifier()
        cat.load_model(str(folder/(key+'.cbm')))
        models[key]=(cat,lgb.Booster(model_file=str(folder/(key+'.txt'))))
    base=read(folder/'ranking.json')
    result={'cal':{}}
    for group in (c,d):
        data=pack(group,truth)
        pred,x=predict(data,models,base)
        scores=((x-conf['mean'])/conf['sd'])@conf['weights']+conf['intercept']
        if group is c:
            v=sorted(map(float,scores))
            for j in range(0,len(v),100):print('ECDF',json.dumps(v[j:j+100]))
            assert len(v)==1592
        masses={key:[] for key in KEYS}
        labels={key:[] for key in KEYS}
        for i,r in enumerate(data[3]):
            z=np.asarray(base['coefficients'])@matrix_for(r,np.asarray(base['mean']),np.asarray(base['scale'])).T
            w=strengths(z,base['temperatures'])
            for key in KEYS:
                k=int(key[0])
                seq=pred[key][i,3 if key.endswith('D') else 0].tolist()
                if key=='4O':
                    seq=best((strengths(z,[1]*5)/strengths(z,[1]*5).sum(axis=1,keepdims=True))[None,:,:],4,True)[0].tolist()
                actual=data[2][i,:k].tolist()
                masses[key].append((ordered if key.endswith('O') else unordered)(w,seq))
                labels[key].append(int(seq==actual if key.endswith('O') else set(seq)==set(actual)))
        for key in KEYS:
            p=np.array(masses[key]);y=np.array(labels[key])
            z=logit(p.clip(1e-10,1-1e-10))
            if group is c:
                def obj(a):
                    q=z+a[0]+a[1]*(z+4)
                    return (np.logaddexp(0,q)-y*q).sum()+5*a@a
                a=minimize(obj,np.zeros(2),method='L-BFGS-B',bounds=[(-2,2),(-.6,.6)]).x if key.endswith('D') else np.zeros(2)
                result['cal'][key]=a.tolist()
            a=result['cal'][key]
            q=expit(z+a[0]+a[1]*(z+4))
            q[p>=1-1e-9]=1.
            print('DIAG',key,len(p),int(y.sum()),p.sum(),q.sum(),np.mean((p-y)**2),np.mean((q-y)**2))
        if group is c: print('CALIB',json.dumps(result))
if __name__=='__main__':main()
