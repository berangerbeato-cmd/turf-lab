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
        from scripts.benter59_grid import selections
        nums=[1,2,4,5,6,7,8,9,10]
        b=selections(dict(numbers=nums,Benter59=dict(weights=[[1.]*9]*5)),set(nums))
        assert b['5O']['numbers']==nums[:5] and abs(b['5D']['p']-120*b['5O']['p'])<1e-10
        rows=[(datetime.time(14,15),'R1C1','Essai',9,d),(datetime.time(15),'R1C2','Essai',9,d)]
        render('2026-12-20',rows,'COMPLETE',path,benter={'R1C1':b})
        wb=load_workbook(path)
        assert wb.sheetnames==['Synthèse'] and wb.active.auto_filter.ref=='A4:N6'
        assert all('%' in wb.active.cell(5,j).value for j in range(11,15))
        assert wb.active['K6'].value=='Indisponible' and wb.active['E6'].value==d['confidence']
        wb.close()
        from scripts.fusion59_grid import DailyFusion59
        f=DailyFusion59('2026-12-20')
        grid=f.select(nums,np.array([h['features']+[0.]*9 for h in active(row)]))
        assert all(len(set(grid[k]))==int(k[0]) and set(grid[k])<=set(nums) for k in grid)
        render('2026-12-20',rows,'COMPLETE',path,benter={'R1C1':b},fusion59={'R1C1':grid})
        wb=load_workbook(path)
        sh=wb.active
        assert sh.auto_filter.ref=='A4:R6' and sh['O6'].value=='Indisponible'
        assert sh['E5'].value==d['confidence'] and '%' in sh['K5'].value
        for j,k in enumerate(('4O','4D','5O','5D'),15):
            assert sh.cell(5,j).value==' – '.join(map(str,grid[k]))
        wb.close()
        print('Fusion59 columns verified')
        print('Fusion and Benter59 single-sheet preflight passed')
