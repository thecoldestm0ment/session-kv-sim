import csv,json,hashlib,statistics as st
from pathlib import Path
r=Path(__file__).resolve().parent
def loads(p):return [json.loads(x) for x in p.read_text().splitlines() if x]
def counter(p):return sum(float(l.split()[-1]) for l in p.read_text().splitlines() if l.startswith('sglang:linker_load_tokens_total{') or l.startswith('sglang:linker_load_tokens_total '))
def write(n,ls):
 if not ls:return
 with (r/n).open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=ls[0].keys());w.writeheader();w.writerows(ls)
def sse(p,req):
 a=(p/(req['stage']+'.sse')).read_text().splitlines();assert 'data: [DONE]' in a
 z=[json.loads(x[5:]) for x in a if x.startswith('data:') and x[5:].strip()!='[DONE]'][-1]
 assert z['output_ids']==req['output'] and z['meta_info']['cached_tokens']==req['meta']['cached_tokens'] and z['meta_info'].get('cached_tokens_details')==req['meta'].get('cached_tokens_details')
 assert abs((req['first_ns']-req['start_ns'])/1e6-req['ttft_ms'])<1e-6
def hint_proof(p,x,req,expected_id):
 ev=loads(p/'control/events.jsonl');before=next(e for e in ev if e['ticket_id']==expected_id and e['event']=='hint_received')
 ready=next(e for e in ev if e['ticket_id']==expected_id and e['event']=='native_ready')
 arrival=next(e for e in ev if e['ticket_id']==expected_id and e['event']=='demand_arrival')
 known=json.loads((p/'prior_observation.json').read_text());n=2048
 assert before['known_hash']==hashlib.sha256(json.dumps(known['prior_ids'][:n]).encode()).hexdigest() and known['completed_before_hint_ns']<before['monotonic_ns']
 assert before['device_before']==0 and ready['loaded_tokens']==n==ready['matched_device_tokens'] and before['monotonic_ns']<ready['monotonic_ns']<req['start_ns']<arrival['monotonic_ns'] and arrival['match'] and arrival['verdict']=='ready_match'
 assert req['meta']['cached_tokens']==n and req['meta']['cached_tokens_details']['device']==n and req['meta']['cached_tokens_details'].get('storage',0)==0
 server=(p/'server.log').read_text(); ix=server.index(f'rid=__p3hint_{expected_id}');post=server[ix:];g=post.index('POST /generate')
 assert 'Prefill batch' not in post[:g] and 'Decode batch' not in post[:g]
 return (req['start_ns']-ready['monotonic_ns'])/1e6,(ready['monotonic_ns']-before['monotonic_ns'])/1e6
p=r/'runs/b0_dram_attempt2';x=json.loads((p/'result.json').read_text());b,z=x['baseline'],x['hinted'];sse(p,b);sse(p,z);g,load=hint_proof(p,x,z,1)
assert b['output']==z['output'] and b['prompt_hash']==z['prompt_hash'] and b['meta']['cached_tokens_details']==dict(device=0,host=0,storage=2048)
assert counter(p/'baseline_after.prom')-counter(p/'baseline_before.prom')==2048 and counter(p/'hint_ready.prom')-counter(p/'hint_before.prom')==2048 and counter(p/'hint_after.prom')-counter(p/'hint_ready.prom')==0
print('functional positive via raw',g,load,'original parser label',x['verdict'])
fixed={};rows=[]
for f in sorted((r/'runs').glob('f*/fixed-result.json')):
 p=f.parent;x=json.loads(f.read_text());m=x['policy'];s=x['seed'];z=x['return_req'];qs=loads(p/'requests.jsonl')
 for q in qs:sse(p,q)
 b=counter(p/'measure_before.prom');q=counter(p/'measure_prearrival.prom');a=counter(p/'measure_after.prom')
 assert q-b==x['prearrival_delta'] and a-q==x['arrival_delta'] and len(qs)==10
 d=z['meta']['cached_tokens_details'] or {};advance=load=None
 if m=='hint' and x['verdict']=='positive':advance,load=hint_proof(p,x,z,1)
 valid=bool(x['prearrival_check_precedes'] and abs(x['arrival_offset_ms']-500)<10 and z['output']==x['warm_return']['output'] and x['verdict'] in ('positive','baseline'))
 row=dict(seed=s,mode=m,valid=valid,verdict=x['verdict'],pre_free=x['state_before']['free'],offset_ms=x['arrival_offset_ms'],ttft_ms=z['ttft_ms'],workload_elapsed_ms=x['arrival_offset_ms']+z['ttft_ms'],prearrival_load_tokens=q-b,arrival_load_tokens=a-q,device=d.get('device',0),storage=d.get('storage',0),ready_before_arrival_ms=advance,hint_to_ready_ms=load,prompt_hash=z['prompt_hash'],output=z['output'][0],storage_wait_ms=z['meta']['storage_prefetch_wait']*1000)
 manifest=[(q['stage'],q['prompt_hash'],q['output']) for q in qs]
 fixed[m,s]=(row,manifest);rows.append(row)
write('fixed-individual.csv',rows)
pairs=[]
for s in range(3):
 if not all((m,s) in fixed for m in ('hint','baseline')):continue
 b,bm=fixed['baseline',s];h,hm=fixed['hint',s]
 same=bm==hm and h['pre_free']==b['pre_free'] and b['prompt_hash']==h['prompt_hash'] and b['output']==h['output']
 valid=bool(same and h['valid'] and b['valid'] and b['verdict']=='baseline' and h['verdict']=='positive')
 pairs.append(dict(seed=s,valid=valid,same_input_output_state=same,baseline_ms=b['ttft_ms'],hint_ms=h['ttft_ms'],delta_ms=b['ttft_ms']-h['ttft_ms'],baseline_elapsed_ms=b['workload_elapsed_ms'],hint_elapsed_ms=h['workload_elapsed_ms'],elapsed_delta_ms=b['workload_elapsed_ms']-h['workload_elapsed_ms'],ready_before_arrival_ms=h['ready_before_arrival_ms'],hint_to_ready_ms=h['hint_to_ready_ms'],baseline_load_total=b['prearrival_load_tokens']+b['arrival_load_tokens'],hint_load_total=h['prearrival_load_tokens']+h['arrival_load_tokens'],baseline_critical_load_tokens=b['arrival_load_tokens'],hint_critical_load_tokens=h['arrival_load_tokens']))
write('fixed-pairs.csv',pairs);print('fixed valid',sum(x['valid'] for x in pairs),'/',len(pairs))
for p in pairs:print(p)
control=list((r/'runs').glob('controls_*/control-results.json'))
if control:
 a=json.loads(control[0].read_text());print('native controls',[(x['case'],x['verdict']) for x in a])
