from bisect import bisect_right
from scipy.special import expit,logit
from turf_lab.stage_ranking import strengths,ordered,unordered
from scripts.fusion_prospective import bundle,infer,active,matrix_for,read,np
from pathlib import Path

def dashboard(row):
    from scripts.daily_release import release,ROOT
    release()
    models,base,conf,lock=bundle(ROOT/'fusion')
    ref=read(ROOT/'daily_percentiles.json')
    assert lock==ref['lock']
    f=infer(row,models,base,conf)
    nums=[h['number'] for h in active(row)]
    raw=np.array(base['coefficients'])@matrix_for(row,np.asarray(base['mean']),np.asarray(base['scale'])).T
    w=strengths(raw,base['temperatures'])
    values=ref['scores']
    assert len(values)==1068 and values==sorted(values)
    out=dict(component_ranks=f["ranks"],confidence=100*bisect_right(values,f['confidence'])//len(values),score=f['confidence'],lock=lock)
    for k,name in [('4O','Full50_search'),('4D','Fusion'),('5O','Full50'),('5D','Fusion')]:
        seq=f['ranks'][k][name]
        order=k.endswith('O')
        ix=[nums.index(n) for n in seq]
        raw_p=float((ordered if order else unordered)(w,ix))
        assert 0<raw_p<=1+1e-8
        a,b=ref['cal'][k]
        z=logit(np.clip(raw_p,1e-10,1-1e-10))
        p=1. if raw_p>=1-1e-9 else float(expit(z+a+b*(z+4)))
        out[k]=dict(numbers=seq if order else sorted(seq),p=p,raw=raw_p,model=name)
    return out

if __name__=='__main__':
    import tempfile,datetime
    from scripts.daily_grid import render,load_workbook
    row=dict(runners=[dict(number=i+1,non_runner=i==2,features=[float(i%3)/10]*50) for i in range(10)])
    d=dashboard(row)
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'synthetic.xlsx'
        render('2026-12-20',[(datetime.time(14,15),'R1C1','Essai',9,d)],'COMPLETE',path)
        sh=load_workbook(path).active
        assert sh['E5'].value==d['confidence'] and all('%' in sh.cell(5,j).value for j in range(6,10))
        assert sh.auto_filter.ref=='A4:J5'
        assert all(3 not in d[k]['numbers'] for k in ('4O','4D','5O','5D'))
        render('2026-12-20',[],'NO_ELIGIBLE',path)
        print('Fusion single-sheet preflight passed')
