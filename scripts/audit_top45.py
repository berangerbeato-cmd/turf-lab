"""Exact order and set accuracy on the same unique 5-place historical finishes."""
from scripts.retrain_dec20 import load, split, read, predict, f, Path, sys, json

def measure(rows,truth,ranker=None,probs=None):
    counts = {str(k):dict(ordered=0,unordered=0) for k in (4,5)}
    seen = 0
    for r in rows:
        rid = r['race_id']
        actual = truth[rid]
        if actual is None:
            continue
        if ranker is None:
            p = probs[rid]
            pred = sorted(p,key=lambda n:(-p[n],n))[:5]
        else:
            pred = list(f.rank_top5(r,ranker))
        assert len(set(pred)) == len(set(actual)) == len(actual) == len(pred) == 5
        seen += 1
        for k in (4,5):
            counts[str(k)]['ordered'] += int(pred[:k]==actual[:k])
            counts[str(k)]['unordered'] += int(set(pred[:k])==set(actual[:k]))
    assert seen == 4574
    return dict(n=seen,counts=counts)

def main(name):
    folder=Path('archive')
    lock=read(folder/'frozen.json')
    assert lock['candidate']==name+'-R'
    assert all(f.sha(folder/(k+'.json'))==v for k,v in lock['hashes'].items())
    previous=read(folder/'comparison.json')
    rows,records,_=load(name)
    test=split(rows)[-1]
    truth={r['race_id']:f.finish(r['participants']) for r in records}
    if name=='V3':
        old=measure(test,truth,probs=f.read_original_v3_test())
        ps=predict(test,dict(winner=read(folder/'winner.json')))
        new=measure(test,truth,probs={r['race_id']:p for r,p in zip(test,ps,strict=True)})
    else:
        original=f.frozen()[0]['ranking'] if name=='V4' else read('models/v4_full50_research/ranking.json')
        old=measure(test,truth,original)
        new=measure(test,truth,read(folder/'ranking.json'))
    result={'original':old,'candidate':new}
    for key,res in result.items():
        for k,c in res['counts'].items():
            assert c['ordered']<=c['unordered']==previous[key]['ranking'][k]['exact_count']
    print('TOP45',json.dumps(result))
    Path('top45.json').write_text(json.dumps(result,indent=2))

if __name__=='__main__':
    main(sys.argv[1])
