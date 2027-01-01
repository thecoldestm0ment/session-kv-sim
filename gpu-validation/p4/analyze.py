import json,csv,statistics as S,hashlib,re
from pathlib import Path
from collections import defaultdict
p=Path(__file__).resolve().parent
arms=['jit','always','select']
cases=['wide_hit','tight_hit','wide_wrong','tight_wrong','tight_overlap','wide_smallhit']
def write(name,rows):
 if not rows:return
 with (p/name).open('w',newline='') as f:
  w=csv.DictWriter(f,list(rows[0]));w.writeheader();w.writerows(rows)
def h(o):return hashlib.sha256(json.dumps(o,sort_keys=True).encode()).hexdigest()
rows=[];trip=[];info={}
for f in sorted(p.glob('runs/main*_s*/result.json')):
 z=json.loads(f.read_text());d=f.parent;evt=d/'control/events.jsonl';ev=list(map(json.loads,evt.read_text().splitlines())) if evt.exists() else []
 stats=z['events'];pub=next((e['loaded_tokens'] for e in ev if e['event']=='native_ready'),0)
 requested=z['n']*stats['native_starts'];targets=z['actual'];dev=lambda x:(x['meta'].get('cached_tokens_details') or {}).get('device',0)
 recs=list(map(json.loads,(d/'requests.jsonl').read_text().splitlines()))
 starts=next((e['monotonic_ns'] for e in ev if e['event']=='hint_received'),None);ready=next((e['monotonic_ns'] for e in ev if e['event']=='native_ready'),None)
 sched=next((e for e in ev if e['event']=='demand_arrival'),{})
 devhitA=dev(targets['A']) if 'A' in targets else 0
 # Only already-observed and published, but unused by real requests THROUGH trial horizon.
 useful=min(devhitA,pub)
 n=z['n'];c=z['case'];a=z['policy'];s=z['seed']
 outs={k:(x['prompt_hash'],x['output']) for k,x in targets.items()}
 offsets={k:(x['start_ns']-z['t0_ns'])/1e6 for k,x in targets.items()}
 timing=max(abs(ms-({'A':65,'B':30}[k] if c=='tight_overlap' else 500)) for k,ms in offsets.items())
 for k,x in targets.items():
  ds=x['meta'].get('cached_tokens_details') or {}
  row=dict(seed=s,case=c,arm=a,req=k,free=z['free'],reason=stats['reason'],hint_tokens=n,posted_ms=round(offsets[k],3),ttft_ms=x['ttft_ms'],output=x['output'],device=ds.get('device',0),host=ds.get('host',0),storage=ds.get('storage',0),server_sched=x['meta'].get('time_stats',{}).get('forward_entry_time',None),prompt_sha=x['prompt_hash'])
  rows.append(row)
 idle=[]
 before=starts if starts else 0
 earliest=min(x['start_ns'] for x in targets.values());firstready_gap=round((earliest-ready)/1e6,3) if ready else None
 info[s,c,a]=dict(case=c,seed=s,arm=a,free=z['free'],prep=h(z['prep_hashes']),input_output=h(outs),hint=z['hint_hash'],reason=stats['reason'],total=z['total_load_tokens'],demand=z['critical_demand_tokens'],issued=requested,published_hint=pub,useful_hint=useful,unused_published=pub-useful,cancel=stats['cancel'],first_ready_before_ms=firstready_gap,real_requests=len(targets),complete=len(recs),A=targets.get('A',{}).get('ttft_ms'),B=targets.get('B',{}).get('ttft_ms'),C=targets.get('C',{}).get('ttft_ms'),elapsed_ms=z['all_elapsed_ms'],arrival_maxerr_ms=round(timing,3),first_demand_disposition=sched.get('verdict'),AB_overlap=(max(x['start_ns'] for x in targets.values())<min(x['first_ns'] for x in targets.values())) if len(targets)>1 else None)
for s in range(3):
 for c in cases:
  vals=[info.get((s,c,a)) for a in arms]
  if not all(vals):continue
  matched=all(len({v[q] for v in vals})==1 for q in ['free','prep','input_output','hint','real_requests'])
  for k in ['A','B','C','elapsed_ms','total','demand','issued','published_hint','useful_hint','unused_published']:
   if vals[0][k] is None:continue
   x,y,z=[v[k] for v in vals]
   trip.append(dict(seed=s,case=c,metric=k,matched=matched,jit=x,always=y,select=z,jit_minus_select=x-z,always_minus_select=y-z,jit_minus_always=x-y))
summary=[]
for c in cases:
 for k in ['A','B','C','elapsed_ms','total','demand','issued','published_hint','useful_hint','unused_published']:
  ts=[r for r in trip if r['matched'] and r['case']==c and r['metric']==k]
  if not ts:continue
  summary.append(dict(case=c,metric=k,n=len(ts),**{q:round(S.median(r[q] for r in ts),3) for q in ['jit','always','select','jit_minus_select','always_minus_select','jit_minus_always']},min_jit_minus_select=round(min(r['jit_minus_select'] for r in ts),3),max_jit_minus_select=round(max(r['jit_minus_select'] for r in ts),3),min_always_minus_select=round(min(r['always_minus_select'] for r in ts),3),max_always_minus_select=round(max(r['always_minus_select'] for r in ts),3)))
write('individual.csv',rows);write('runs.csv',list(info.values()));write('triples.csv',trip);write('summary.csv',summary)
print('runs',len(info),'triples',len({(r['seed'],r['case']) for r in trip if r['matched']}),'unmatched',[(r['seed'],r['case']) for r in trip if not r['matched'] and r['metric']=='total'])
for r in summary:
 if r['metric'] in ('A','B','C','total','unused_published'):print(r['case'],r['metric'],r['n'],r['jit'],r['always'],r['select'],r['always_minus_select'])
