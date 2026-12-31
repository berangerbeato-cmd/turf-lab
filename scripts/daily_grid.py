"""Single-sheet daily export. Only verified evidence from this run."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import os,json,sys,tempfile
from openpyxl import Workbook,load_workbook
from openpyxl.styles import Alignment,Font,PatternFill
from openpyxl.utils import get_column_letter
from scripts.daily_excel_full50 import result,read

KEYS=['4O','4D','5O','5D']
def percent(p):
    if not 0<p<=1:raise ValueError('invalid event probability')
    return '< 0,001 %' if p<.00001 else (f'{100*p:.3f}' if p<.001 else f'{100*p:.2f}').replace('.',',')+' %'

def display(r):
    n=r['confidence']
    assert isinstance(n,int) and 0<=n<=100
    items=[];sets=[]
    for key in KEYS:
        v=r[key];nums=v['numbers']
        assert len(nums)==len(set(nums))==int(key[0])
        sets.append(set(nums))
        items.append(' – '.join(map(str,nums))+'\n'+percent(v['p']))
    return [n,*items,' · '.join(map(str,sorted(set.intersection(*sets)))) or '—']

def benter_cells(grid):
    if not grid:
        return ['Indisponible',None,None,None]
    return [' – '.join(map(str,grid[k]['numbers']))+'\n'+percent(grid[k]['p']) for k in KEYS]

def render(day,rows,status,output,replay=False,benter=None,fusion59=None):
    w=Workbook();s=w.active;s.title='Synthèse'
    s.sheet_view.showGridLines=False;s.sheet_view.zoomScale=85
    s.freeze_panes='C5';s.print_title_rows='1:4'
    s.sheet_properties.pageSetUpPr.fitToPage=True
    s.page_setup.orientation='landscape';s.page_setup.fitToWidth=1;s.page_setup.fitToHeight=0
    def cell(i,j,v,bg,fg='17324B',bold=False,size=11,align='center'):
        c=s.cell(i,j,v)
        c.fill=PatternFill('solid',fgColor=bg)
        c.font=Font(name='Calibri',size=size,bold=bold,color=fg)
        c.alignment=Alignment(horizontal=align,vertical='center',wrap_text=True,indent=int(align=='left'))
        return c
    last=18 if fusion59 is not None else 14 if benter is not None else 10
    def band(i,v,bg,fg,size):
        s.merge_cells(start_row=i,end_row=i,start_column=1,end_column=10)
        cell(i,1,v,bg,fg,True,size,'left')
    for j,width in enumerate([11,11,22,12,16,24,24,26,26,21,23,23,26,26,23,23,26,26][:last],1):
        s.column_dimensions[get_column_letter(j)].width=width
    label={'COMPLETE':'Historique et calculs vérifiés','INCOMPLETE':'INCOMPLET • consulter GitHub','NO_ELIGIBLE':'Aucune course éligible'}[status]
    if replay: label='Recalcul rétrospectif sur données d’avant-course'
    band(1,'TURF LAB     /     '+datetime.fromisoformat(day).strftime('%d.%m.%Y')+'      •      '+str(len(rows))+' courses      /      '+label,'123149','FFFFFF',15)
    band(2,'Sans recul   •   Confiance sur 100 parmi 1 068 courses    /    Rouge < 50    ·    Orange 50–69    ·    Jaune 70–79    ·    Vert ≥ 80    /    % de réussite estimé par sélection','E3F3EF','135E59',11)
    band(3,'Ordre exact  •  Full50 optimisé (4) et original (5)      /      Sans ordre  •  Fusion, ordre exact inclus      /      Consensus  •  Numéros communs aux quatre sélections','EFF4F7','36556B',10)
    if benter is not None:
        for i,label in enumerate([
            f'BENTER59     /     {len(benter)} sur {len(rows)} courses',
            'Probabilités du modèle expérimental · confiance et consensus inchangés',
            'Mêmes chevaux en ordre et sans ordre · le pourcentage sans ordre inclut toutes les permutations'
        ],1):
            s.merge_cells(start_row=i,end_row=i,start_column=11,end_column=14)
            cell(i,11,label,'503B78' if i==1 else 'F0ECF8','FFFFFF' if i==1 else '503B78',True,14 if i==1 else 10)
        for j,k in enumerate(KEYS,11):
            cell(4,j,'Benter59 · Top '+k[0]+'\n'+('ordre' if k[1]=='O' else 'sans ordre'),'624A88' if j%2 else '493369','FFFFFF',True,10)
    if fusion59 is not None:
        for i,label in enumerate([
            f'FUSION59     /     {len(fusion59)} sur {len(rows)} courses',
            'Benter59, LightGBM59 et CatBoost59 · mêmes poids',
            'Classements expérimentaux sans probabilité calibrée · hors consensus'
        ],1):
            s.merge_cells(start_row=i,end_row=i,start_column=15,end_column=18)
            cell(i,15,label,'11566B' if i==1 else 'E4F3F8','FFFFFF' if i==1 else '11566B',True,14 if i==1 else 10)
        for j,k in enumerate(KEYS,15):
            cell(4,j,'Fusion59 · Top '+k[0]+'\n'+('ordre' if k[1]=='O' else 'sans ordre'),'19657B' if j%2 else '114B61','FFFFFF',True,10)
    for i,h in enumerate([34,24,23,32],1):s.row_dimensions[i].height=h
    for j,title in enumerate(['Heure','Course','Hippodrome','Partants','Confiance','Top 4 · ordre','Top 4 · sans ordre','Top 5 · ordre','Top 5 · sans ordre','Consensus'],1):
        cell(4,j,title,'116D69' if j in (7,9) else '244762','FFFFFF',True)
    for i,(start,race,venue,count,data) in enumerate(rows,5):
        s.row_dimensions[i].height=43
        values=[start,race,venue,count]+(display(data) if data else [None,'Indisponible',None,None,None,None])
        if benter is not None:
            values.extend(benter_cells(benter.get(race)))
        if fusion59 is not None:
            grid=fusion59.get(race)
            values.extend([' – '.join(map(str,grid[k])) for k in KEYS] if grid else ['Indisponible',None,None,None])
        for j,v in enumerate(values,1):
            bg=(('E1F2F1' if i%2 else 'EDF9F8') if j in (7,9) else ('F1F5F9' if i%2 else 'FFFFFF'))
            if j>=11:
                bg=('EEE8F8' if i%2 else 'F6F2FC') if not j%2 else ('F6F2FC' if i%2 else 'FFFFFF')
            if j>=15:
                bg=('D9EFF5' if i%2 else 'EAF7FA') if not j%2 else ('EDF7FA' if i%2 else 'FFFFFF')
            if j==5 and data:
                bg=['F9DEDB','FBE8D3','FFF1BB','D9F0CE','AAE6D0'][sum(v>=q for q in (50,70,80,90))]
            c=cell(i,j,v,bg,bold=j in (2,5,7,9),align='left' if j==3 else 'center')
            if j==1:c.number_format='hh:mm'
            if j==5 and data:
                tone=['B32130','9C4907','795700','18713A','00613D'][sum(v>=q for q in (50,70,80,90))]
                c.font=Font(name='Calibri',size=12,bold=True,color=tone)
                c.number_format='"●  "0" / 100"'
    s.auto_filter.ref='A4:'+get_column_letter(last)+str(4+len(rows))
    Path(output).parent.mkdir(exist_ok=True,parents=True)
    w.save(output)
    check=load_workbook(output)
    assert check.sheetnames==['Synthèse'] and check.active.max_column==last and check.active.max_row==4+len(rows)
    check.close()

def export():
    env=os.environ;day=env['DAY'];run=env['GITHUB_RUN_ID'];attempt=env['GITHUB_RUN_ATTEMPT']
    plan=read('daily-plan/batch-plan.json') if env['PLAN_RESULT']=='success' else None
    rows=[];ok=plan is not None and env['HISTORY_RESULT']=='success' and env['ROUTE_RESULT']=='success'
    benter={};engine=None
    fusion59={};fusion_engine=None
    if (plan or {}).get('include'):
        try:
            from scripts.benter59_grid import DailyBenter
            engine=DailyBenter(day)
        except Exception as exc:
            print('::warning::Benter59 unavailable',exc)
        try:
            from scripts.fusion59_grid import DailyFusion59
            fusion_engine=DailyFusion59(day)
        except Exception as exc:
            print('::warning::Fusion59 unavailable',exc)
    for row in (plan or {}).get('include',[]):
        r=result(row,day,run,attempt)
        start=datetime.fromisoformat(row['scheduled_start']).astimezone(ZoneInfo('Europe/Paris')).time()
        data=None;count=None
        try:
            if not all(r[m]=='VERIFIED' for m in ['v3','v4','full50']):raise ValueError(r['error'])
            st=read(r['source']);item=st['dashboard']
            if st.get('release')!='50849480651':raise ValueError('Wrong daily model release')
            active={p[0] for p in r['rows'] if p[2]=='PARTANT'}
            assert all(set(item[k]['numbers'])<=active for k in KEYS)
            display(item);data=item;count=len(active)
        except (ValueError,KeyError,AssertionError,TypeError,OSError) as exc:
            print('Unavailable',row['race'],exc);ok=False
        if data and engine is not None:
            try:
                grid=engine.get(r['source'],active)
                benter_cells(grid)
                benter[row['race']]=grid
            except Exception as exc:
                print('::warning::Benter59 unavailable',row['race'],exc)
        if data and fusion_engine is not None:
            try:
                fusion59[row['race']]=fusion_engine.get(r['source'],active,engine)
            except Exception as exc:
                print('::warning::Fusion59 unavailable',row['race'],exc)
        rows.append((start,row['race'],row.get('venue'),count,data))
    ok=ok and env['INFERENCE_RESULT']==('success' if rows else 'skipped')
    status=('COMPLETE' if rows else 'NO_ELIGIBLE') if ok else 'INCOMPLETE'
    path=Path(sys.argv[1])
    render(day,sorted(rows),status,path,benter=benter,fusion59=fusion59)
    meta=dict(fusion59_verified=len(fusion59),benter59_verified=len(benter),day=day,run=run,attempt=attempt,event=env['GITHUB_EVENT_NAME'],status=status,file=str(path),races=len(rows),verified=sum(r[-1] is not None for r in rows),history=env['HISTORY_RESULT'],models=env['MODELS_RESULT'])
    path.with_suffix('.json').write_text(json.dumps(meta,indent=2))
    if status=='COMPLETE':
        Path('reports/daily_excel/verified.json').write_text(json.dumps(meta,indent=2))
    with open(env['GITHUB_OUTPUT'],'a') as out:print('status='+status,file=out)

if __name__=='__main__':export()
