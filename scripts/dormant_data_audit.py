"""Research inventory of archived raw fields: availability only, never prediction."""
import argparse, gzip, hashlib, json, re
from collections import Counter, defaultdict
from datetime import datetime
from itertools import groupby
from pathlib import Path
from zoneinfo import ZoneInfo
CANDIDATES = [
 'avisEntraineur','driverChange','oeilleres','jumentPleine','indicateurInedit','supplement','engagement',
 'proprietaire','eleveur','robe.code','race','allure','musique','nombreCourses','nombreVictoires',
 'nombrePlaces','nombrePlacesSecond','nombrePlacesTroisieme','gainsParticipant.gainsCarriere',
 'gainsParticipant.gainsAnneeEnCours','gainsParticipant.gainsAnneePrecedente','gainsParticipant.gainsPlace',
 'gainsParticipant.gainsVictoires','placeCorde','handicapDistance','deferre','commentaireApresCourse.texte'
]
CAT={'avisEntraineur','driverChange','oeilleres','jumentPleine','indicateurInedit','engagement','race','allure','deferre'}
RACE_FIELDS=['conditions','corde','parcours','conditionSexe','categorieParticularite','montantPrix','montantTotalOffert','ecuries','courseTrackee','replayDisponible']
def get(d,path):
 for k in path.split('.'):
  if not isinstance(d,dict):return None
  d=d.get(k)
 return d
def known(v):return v is not None and (not isinstance(v,(str,list,dict)) or bool(v.strip() if isinstance(v,str) else v))
def usable(v):return known(v) and not (isinstance(v,str) and v.strip().upper() in ('INCONNU','UNKNOWN','NON RENSEIGNE','N/A','-'))
def leaves(d,prefix=''):
 for k,v in d.items():
  q=prefix+k
  if isinstance(v,dict) and v:yield from leaves(v,q+'.')
  else:yield q,v
def key(p):
 z=[p.get(k) for k in ('nom','nomMere','nomPere')]
 if all(isinstance(v,str) and v.strip() for v in z):return tuple(' '.join(v.upper().split()) for v in z)
 return ('ID',str(p['idCheval'])) if p.get('idCheval') else None
def active(r):return [p for p in r.get('participants',[]) if p.get('statut')!='NON_PARTANT']
def extract_prestart(root):
 pre={};stats=Counter();fields=defaultdict(Counter)
 for manifest in sorted((root/'evidence/predictions').glob('*/manifest.json')):
  obj=json.loads(manifest.read_text())
  for label,meta in obj.items():
   m=re.fullmatch(r'(\d{4}-\d{2}-\d{2}_R\d+C\d+)_participants',label)
   if not m or meta.get('status')!=200:continue
   rid=m[1];t=datetime.fromisoformat(meta['fetched_at_utc']).astimezone(ZoneInfo('Europe/Paris'))
   # Conservative by-date check only; same-day observations left out.
   if t.date().isoformat()>=rid[:10]:continue
   raw=gzip.decompress((manifest.parent/meta['file']).read_bytes())
   if hashlib.sha256(raw).hexdigest()!=meta['sha256']:raise ValueError('prestart source digest mismatch')
   participants=json.loads(raw).get('participants',[])
   if not participants:continue
   old=pre.get(rid)
   if old and old[0]>=t:continue
   pre[rid]=(t,participants)
 for rid,(t,ps) in pre.items():
  stats['races']+=1
  for p in ps:
   if p.get('statut')=='NON_PARTANT':continue
   stats['participants']+=1
   for k in CANDIDATES:
    v=get(p,k)
    fields[k]['known']+=int(known(v));fields[k]['usable']+=int(usable(v))
 return pre,dict(stats),{k:dict(v) for k,v in fields.items()}
def run(root,output):
 pre,pre_stats,pre_fields=extract_prestart(root)
 pre_compare=defaultdict(Counter); matched=Counter()
 yearly=defaultdict(Counter); campos=defaultdict(lambda:defaultdict(Counter));cat=defaultdict(lambda:defaultdict(Counter))
 racecoverage=defaultdict(Counter); all_part=Counter();all_course=Counter();seen=set();stats=Counter();hist=[];identity_sets={k:set() for k in ('proprietaire','eleveur')}
 for k in RACE_FIELDS:pass
 def process(r,source):
  rid=r['race_id'];yr=r['date'][:4]
  if rid in seen:stats['duplicate_updates_skipped']+=1;return
  if r.get('country')!='FRA' or str(r.get('course',{}).get('specialite','')).upper() not in ('ATTELE','TROT_ATTELE'):stats['non_scope_skipped']+=1;return
  seen.add(rid);stats[source+'_races']+=1
  ps=active(r);yearly[yr]['races']+=1;yearly[yr]['participants']+=len(ps)
  course=r.get('course',{})
  for k,v in leaves(course):
   if known(v):all_course[k]+=1
  for k in RACE_FIELDS:racecoverage[yr][k]+=int(usable(get(course,k)))
  values=defaultdict(set)
  for p in ps:
   for k,v in leaves(p):
    if known(v):all_part[k]+=1
   h=key(p)
   if h is not None:hist.append((r['date'],h,usable(get(p,'commentaireApresCourse.texte'))))
   for k in CANDIDATES:
    v=get(p,k);c=campos[yr][k];c['known']+=int(known(v));c['usable']+=int(usable(v))
    if usable(v):
     if isinstance(v,(str,int,float,bool)):values[k].add(str(v))
     if k in CAT:cat[yr][k][str(v)]+=1
     if k in identity_sets:identity_sets[k].add(str(v).strip().upper())
    if k=='placeCorde' and isinstance(v,int) and not isinstance(v,bool) and v>0:
     c['positive']+=1;c['positive_equal_numPmu']+=int(v==p.get('numPmu'))
     c['positive_autostart']+=int(r.get('start_type')=='AUTOSTART')
   if r.get('start_type')=='AUTOSTART':yearly[yr]['autostart_participants']+=1
  for k,v in values.items():campos[yr][k]['races_with_variation']+=int(len(v)>1)
  if rid in pre:
   old={ (p.get('numPmu'),key(p)):p for p in pre[rid][1] if key(p) is not None};matched['races']+=1
   for p in ps:
    q=old.get((p.get('numPmu'),key(p)))
    if q is None:continue
    matched['participants']+=1
    for k in CANDIDATES:
     a,b=get(q,k),get(p,k);c=pre_compare[k]
     c['both_known']+=int(usable(a) and usable(b));c['equal_when_known']+=int(usable(a) and usable(b) and a==b)
 for manifest in sorted((root/'data').glob('month_*/manifest.json')):
  m=json.loads(manifest.read_text())
  for f in m.get('partitions',[]):
   raw=gzip.decompress((root/f['file']).read_bytes())
   if hashlib.sha256(raw).hexdigest()!=f['sha256']:raise ValueError('monthly digest mismatch '+f['file'])
   r=json.loads(raw)
   if r['race_id']!=f['race_id']:raise ValueError('race id mismatch')
   process(r,'monthly_verified')
 for path in sorted((root/'data/history_updates').glob('*.json.gz')):
  a=json.loads(gzip.decompress(path.read_bytes()))
  for r in a.get('records',[]):process(r,'update_archived')
 # Historical commentary availability: only strictly earlier dated observations, no future/same day.
 count=Counter();text_history=defaultdict(Counter)
 for day,g in groupby(sorted(hist,key=lambda x:x[0]),key=lambda x:x[0]):
  batch=list(g);yr=day[:4]
  for _,h,t in batch:
   text_history[yr]['identified_participations']+=1
   text_history[yr]['with_1_prior_comment']+=int(count[h]>=1)
   text_history[yr]['with_3_prior_comments']+=int(count[h]>=3)
  for _,h,t in batch:count[h]+=int(t)
 out={'scope':'French harness racing; monthly manifest digests verified; daily update files deduplicated against monthly race IDs, archive-only provenance; active except NON_PARTANT; no real forecasts', 'source_counts':dict(stats),'yearly':{k:dict(v) for k,v in yearly.items()},'participant_field_presence':dict(all_part),'course_field_presence':dict(all_course),'candidate_fields':{y:{k:dict(v) for k,v in x.items()} for y,x in campos.items()},'categorical_counts':{y:{k:dict(v) for k,v in x.items()} for y,x in cat.items()},'course_candidates':{y:dict(x) for y,x in racecoverage.items()},'identity_distinct_counts':{k:len(v) for k,v in identity_sets.items()},'prior_comment_coverage':{y:dict(v) for y,v in text_history.items()},'prestart_previous_day_sample':{'counts':pre_stats,'fields':pre_fields,'matched_historical':dict(matched),'comparison':{k:dict(v) for k,v in pre_compare.items()}},'limitations':['Presence does not prove availability for all historical starts or predictive contribution','Previous-day prestart captures are a limited convenience sample; no inference to all races','Past commentary availability uses archive observation dates rather than independent publication timestamps; no text of target course used as a prestart feature','Fields are descriptive, no private text or individual identity values retained in output. Raw historical updates may differ from frozen monthly partitions; duplicates not used.']}
 Path(output).write_text(json.dumps(out,ensure_ascii=False,indent=2))
 print('SUMMARY',json.dumps({'source_counts':out['source_counts'],'yearly':out['yearly'],'prior_comment_coverage':out['prior_comment_coverage'],'prestart':out['prestart_previous_day_sample'],'identity_distinct_counts':out['identity_distinct_counts']},ensure_ascii=False))
 for y,d in out['candidate_fields'].items():print('FIELDS',y,json.dumps(d,ensure_ascii=False))
 for y,d in out['categorical_counts'].items():print('CATEGORIES',y,json.dumps(d,ensure_ascii=False))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--root',default='.');p.add_argument('--output',default='dormant_audit.json');a=p.parse_args();run(Path(a.root),a.output)
