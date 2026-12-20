"""Offline comparison on the pinned sports archive. No live writes."""
import sys, gc, gzip, json, os
from pathlib import Path
from scripts import v4_full50_research as f
from scripts.train_available_history_v3 import sources
from turf_lab.available_history_research import available_features, variant

def read(p):
    return json.loads(Path(p).read_text())

def load(name):
    if name == 'V3':
        manifest = read('reports/full_history/datasets/manifest.json')
        frames = []
        for meta in manifest['splits'].values():
            assert f.sha(meta['file']) == meta['sha256']
            with gzip.open(meta['file'], 'rt') as stream:
                frames.extend(json.loads(line) for line in stream)
        records, _ = sources()
        base, _ = available_features(records, frames, read('config/available_history_v3.json')['dq_prior_strength'])
        rows = variant(base, 'last5_available_dq20')
    else:
        order, records, manifest = f.rebuild()
        if name == 'Full50':
            f.scalar_features(order, f.read_raw(records))
        rows = sum(order.values(), [])
    return rows, records, manifest

def split(rows):
    assert len(rows) == len({r['race_id'] for r in rows}) == 28591
    bounds = ['2022-01-01','2025-07-01','2025-10-01','2026-01-01','2026-10-01']
    groups = [[r for r in rows if lo <= r['date'] < hi] for lo,hi in zip(bounds,bounds[1:])]
    assert all(groups) and sum(map(len,groups)) == len(rows) and len(groups[-1]) == 4661
    return groups

def raw(rows, model):
    return [f.probabilities(r,model) for r in rows]

def predict(rows, bundle):
    p = f.temper(rows,raw(rows,bundle['winner']['model']),bundle['winner']['temperature'])
    if 'dq' in bundle:
        ctx = bundle['context']
        p = f.tilt(rows,f.context(rows,p,ctx['context']),f.dq_new(rows,bundle['dq']),ctx['dq_tilt'])
    return p

def evaluate(rows, truth, pp, ranker):
    ranked = f.add_truth(rows,truth)
    by_id = {}
    for r,p in zip(rows,pp,strict=True):
        assert abs(sum(p.values())-1)<1e-6 and min(p.values())>=0
        assert set(p)=={h['number'] for h in r['runners']}
        by_id[r['race_id']] = sorted(p,key=lambda n:(-p[n],n))[:5]
    ranks = [f.rank_top5(r,ranker) if ranker else by_id[r['race_id']] for r in ranked]
    return dict(winner=f.score(rows,pp)['overall'],ranking=f.ranking_metrics(ranked,ranks))

def main(name):
    width = {'V3':42,'V4':47,'Full50':50}[name]
    rows, records, manifest = load(name)
    assert all(len(h['features'])==width for r in rows for h in r['runners'])
    train, tune, cal, test = split(rows)
    official = {r['race_id']:r for r in records}
    truth = {k:f.finish(r['participants']) for k,r in official.items()}
    policy = read('config/v4_multifeature_training.json')
    gc.collect()
    report = dict(candidate=name+'-R',features=width,production_changed=False,
        historical_test_reused=True,source='18f4e51711b6cae47f38b504097c26d17545b3b6',
        code=os.getenv('GITHUB_SHA'),splits=manifest['splits'],periods={},tuning={})
    for key,g in zip(['fit','selection','calibration','test'],[train,tune,cal,test]):
        dates = [r['date'] for r in g]
        report['periods'][key] = [min(dates),max(dates),len(g)]
    print(report['periods'])
    def fit(group,l2):
        return f.fit_sport(group,l2,policy['winner_iterations'],policy['winner_learning_rate'])
    for l2 in [.03,.1,.3]:
        model = fit(train,l2)
        loss = f.score(tune,raw(tune,model))['overall']['log_loss']
        report['tuning'][l2] = loss
        print('Selection',l2,loss)
    best = min(report['tuning'],key=report['tuning'].get)
    learning = train+tune
    winner = fit(learning,best)
    temperature = f.calibrate_temperature(cal,raw(cal,winner))
    bundle = dict(winner=dict(model=winner,temperature=temperature,features=width))
    if name!='V3':
        bundle['ranking'] = f.fit_ranker(f.add_truth(learning,truth),f.add_truth(cal,truth),policy)
        dq = f.dq_fit(learning,official,winner['transform'])
        dq['features'] = width
        p = predict(cal,bundle)
        ctx = f.fit_context_temperatures(cal,p)
        tilt = f.fit_tilt(cal,f.context(cal,p,ctx),f.dq_new(cal,dq))
        bundle.update(dq=dq,context=dict(context=ctx,dq_tilt=tilt))
    out = Path('retrained')
    out.mkdir(exist_ok=True)
    for k,obj in bundle.items():
        (out/(k+'.json')).write_text(json.dumps(obj,allow_nan=False))
    report['hashes'] = {k:f.sha(out/(k+'.json')) for k in bundle}
    (out/'frozen.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    ranker = None
    if name=='V3':
        old = f.read_original_v3_test()
        baseline = [old[r['race_id']] for r in test]
    elif name=='V4':
        baseline = f.baseline_v4(test)
        ranker = f.frozen()[0]['ranking']
    else:
        root = Path('models/v4_full50_research')
        hashes = read(root/'frozen.json')['model_hashes']
        assert all(f.sha(root/k)==v for k,v in hashes.items())
        original = {k:read(root/(k+'.json')) for k in bundle}
        baseline = predict(test,original)
        ranker = original['ranking']
    new = predict(test,bundle)
    result = dict(original=evaluate(test,truth,baseline,ranker),
        candidate=evaluate(test,truth,new,bundle.get('ranking')),
        paired=f.paired(test,baseline,new,repetitions=500))
    (out/'comparison.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    print(json.dumps(result))

if __name__=='__main__':
    main(sys.argv[1])
