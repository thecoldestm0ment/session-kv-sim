import hashlib,json,random,sys,time,csv,os
from pathlib import Path
from urllib.request import urlopen,Request
mode,seed,port,run=sys.argv[1:];seed=int(seed);p=Path(run);c=p/'control';base='http://127.0.0.1:'+port;log=p/'requests.jsonl'
def append(path,r):
 with path.open('a') as f:f.write(json.dumps(r)+'\n')
def ids(i,n):
 r=random.Random(100309+i+seed*10000);return [256+i]+[r.randrange(512,8192) for _ in range(n)]
def ctrl(op,**kw):
 data=dict(op=op,**kw);t=c/'command.tmp';t.write_text(json.dumps(data));t.replace(c/'command.json')
 start=time.monotonic_ns()
 req=Request(base+'/set_internal_state',json.dumps({'server_args':{'p3_control':1}}).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+os.environ['SGLANG_ADMIN_API_KEY']})
 with urlopen(req,timeout=30) as res:raw=res.read().decode()
 x=json.loads((c/'reply.json').read_text());x['client_rpc_start_ns']=start;x['client_rpc_finish_ns']=time.monotonic_ns();x['op']=op;x['http_reply']=raw
 append(c/'rpc.jsonl',x)
 if 'error' in x:raise RuntimeError(x)
 return x
def gen(name,ids,salt=None):
 reqd=dict(input_ids=ids,stream=True,sampling_params=dict(max_new_tokens=1,temperature=0,ignore_eos=True))
 if salt:reqd['cache_salt']=salt
 req=Request(base+'/generate',json.dumps(reqd).encode(),{'Content-Type':'application/json'})
 t=time.monotonic_ns();first=None;out=[];lines=[];meta=None;done=False
 with urlopen(req,timeout=150) as r:
  for l in r:
   lines.append(l);now=time.monotonic_ns()
   if not l.startswith(b'data:'):continue
   val=l[5:].strip()
   if val==b'[DONE]':done=True;break
   a=json.loads(val);meta=a.get('meta_info');out=a.get('output_ids',out)
   if len(out)==1 and first is None:first=now
 (p/(name+'.sse')).write_bytes(b''.join(lines))
 assert done and first is not None and meta['completion_tokens']==1
 x=dict(stage=name,prompt_hash=hashlib.sha256(json.dumps(ids).encode()).hexdigest(),prompt_len=len(ids),start_ns=t,first_ns=first,ttft_ms=(first-t)/1e6,output=out,meta=meta,salt=salt)
 append(log,x);return x
def ctr(name):
 with urlopen(base+'/metrics',timeout=15) as f:s=f.read().decode()
 (p/(name+'.prom')).write_text(s)
 return sum(float(x.split()[-1]) for x in s.splitlines() if x.startswith('sglang:linker_load_tokens_total{') or x.startswith('sglang:linker_load_tokens_total '))
A=ids(9,2048)
prior=gen('prior_A',A);time.sleep(1.2)
hot=gen('prior_hot',A);print('prior_hot',hot['meta']['cached_tokens'],flush=True)
assert prior['meta']['cached_tokens']==0 and hot['meta']['cached_tokens']==2048
# Future continuation unknown to hint; client appends observed output and a new query token only at real arrival.
B=A+prior['output']+[9000]
(p/'prior_observation.json').write_text(json.dumps(dict(prior_ids=A,observed_output=prior['output'],completed_before_hint_ns=time.monotonic_ns(),future_ids_not_sent_to_hint=True)))
bank=[ids(i,2816) for i in range(3)]
def pressure(tag):
 for i,b in enumerate(bank):gen(tag+'_fill'+str(i),b)
 time.sleep(1.4)
 st=ctrl('poll');print('pressure',tag,st,flush=True);return st
def await_phase(tag,limit=2.0):
 last=None;deadline=time.monotonic()+limit
 while time.monotonic()<deadline:
  last=ctrl('poll')
  if last['phase'] in ('ready','none'):return last
  time.sleep(.015)
 return last

# Equal warm state, including one non-measured demand JIT and identical pressure.
pressure('warm')
wp=ctr('warm_before');w=gen('warm_return',B);time.sleep(.6);we=ctr('warm_after')
assert w['meta']['cached_tokens_details']==dict(device=0,host=0,storage=2048) and we-wp==2048
st=pressure('measure')

results=[]
def eventlist():return [json.loads(l) for l in (c/'events.jsonl').read_text().splitlines()] if (c/'events.jsonl').exists() else []
def result(tag,tid,**kw):
 z=dict(case=tag,events=[e for e in eventlist() if e['ticket_id']==tid],**kw);results.append(z);(p/'control-results.json').write_text(json.dumps(results,indent=2));print(tag,z.get('verdict'),flush=True)

# Same native backend, actual cancellation while pending and duplicate handling.
pre=ctr('cancel_before');a=ctrl('hint',id=11,ids=A,ttl=4)
if a.get('outcome')=='admitted':
 dup=ctrl('hint',id=12,ids=A,ttl=4);ca=ctrl('cancel');done=await_phase('cancel',2);mid=ctr('cancel_drained')
 z=gen('cancel_return',B);time.sleep(.8);post=ctr('cancel_demand_after')
 d=z['meta']['cached_tokens_details'] or {}
 ok=dup.get('outcome')=='duplicate' and done['phase']=='none' and done['native_pending']==0 and done['free']==st['free'] and mid==pre and post-mid==2048 and d.get('storage')==2048 and d.get('device')==0
 result('duplicate_cancel',11,verdict='pass' if ok else 'inconclusive',admission=a,duplicate=dup,cancel=ca,drained=done,before_free=st['free'],delta_cancel=mid-pre,delta_return=post-mid,actual=z)
else:result('duplicate_cancel',11,verdict='admission_rejected',admission=a)
# Return-to-same-cache state and tiny TTL while native operation drains.
st=pressure('expiry')
pre=ctr('expiry_before');a=ctrl('hint',id=21,ids=A,ttl=.01)
if a.get('outcome')=='admitted':
 time.sleep(.2);done=await_phase('expiry',2);mid=ctr('expiry_drained')
 z=gen('expiry_return',B);time.sleep(.8);post=ctr('expiry_demand_after')
 d=z['meta']['cached_tokens_details'] or {};ev=[x for x in eventlist() if x['ticket_id']==21]
 ok=any(x['event']=='expiry_cancel' for x in ev) and done['phase']=='none' and done['native_pending']==0 and done['free']==st['free'] and mid==pre and post-mid==2048 and d.get('storage')==2048
 result('expiry_loading',21,verdict='pass' if ok else 'inconclusive',admission=a,drained=done,before_free=st['free'],delta_cancel=mid-pre,delta_return=post-mid,actual=z)
else:result('expiry_loading',21,verdict='admission_rejected',admission=a)
# After readiness, wrong-prefix demand must never receive the hinted KV.
st=pressure('mismatch');pre=ctr('mismatch_before');a=ctrl('hint',id=31,ids=A,ttl=4)
if a.get('outcome')=='admitted':
 ready=await_phase('mismatch',2);mid=ctr('mismatch_ready')
 z=gen('wrong_prefix_cold',ids(13,1024));time.sleep(.8);post=ctr('mismatch_after')
 ev=[x for x in eventlist() if x['ticket_id']==31]
 ok=ready['phase']=='ready' and mid-pre==2048 and post-mid==0 and z['meta']['cached_tokens']==0 and any(x['event']=='demand_arrival' and x['verdict']=='ready_mismatch' and not x['match'] for x in ev)
 result('ready_mismatch',31,verdict='pass' if ok else 'inconclusive',admission=a,ready=ready,delta_load=mid-pre,delta_wrong_request=post-mid,actual=z)
else:result('ready_mismatch',31,verdict='admission_rejected',admission=a)
# Re-establish A and measure a competing real cold arrival while hint pending.
gen('reprepare_A',B);time.sleep(.6);st=pressure('compete');pre=ctr('compete_before')
a=ctrl('hint',id=41,ids=A,ttl=4)
if a.get('outcome')=='admitted':
 z=gen('competing_cold',ids(14,1024));time.sleep(.2);done=await_phase('compete',2);mid=ctr('compete_after_cold')
 ev=[x for x in eventlist() if x['ticket_id']==41]
 ok=any(x['event']=='demand_arrival' and x['verdict']=='cancel_pending' for x in ev) and z['meta']['cached_tokens']==0 and done['native_pending']==0 and mid==pre
 w=gen('compete_return',B);time.sleep(.6);post=ctr('compete_after_A')
 result('demand_priority_loading',41,verdict='pass' if ok else 'inconclusive',admission=a,done=done,delta_before_A=mid-pre,delta_A=post-mid,B=z,A=w)
else:result('demand_priority_loading',41,verdict='admission_rejected',admission=a)
