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
r={'seed':seed,'policy':mode,'state_before':st,'warm_return':w}
# Fixed horizon chosen in advance and does not depend on readiness.
def until(t):
 time.sleep(max(0,(t-time.monotonic_ns())/1e9))
pre=ctr('measure_before');t0=time.monotonic_ns()+100_000_000
until(t0)
h=ctrl('hint',id=1,ids=A,ttl=4) if mode=='hint' else ctrl('poll')
until(t0+400_000_000)
ready=ctrl('poll')
mid=ctr('measure_prearrival');prearrival_done=time.monotonic_ns()
until(t0+500_000_000)
z=gen('measure_return',B);time.sleep(.6);post=ctr('measure_after')
d=z['meta']['cached_tokens_details'] or {};evp=c/'events.jsonl'
ev=[json.loads(l) for l in evp.read_text().splitlines()] if evp.exists() else []
readiness=[e for e in ev if e['event']=='native_ready' and e['ticket_id']==1]
before=[e for e in ev if e['event']=='hint_received' and e['ticket_id']==1]
positive=bool(mode=='hint' and h.get('outcome')=='admitted' and readiness and before and before[0]['device_before']==0 and readiness[0]['loaded_tokens']==2048 and readiness[0]['matched_device_tokens']==2048 and readiness[0]['monotonic_ns']<z['start_ns'] and mid-pre==2048 and post-mid==0 and d.get('device')==2048 and d.get('host',0)==0 and d.get('storage',0)==0 and z['output']==w['output'])
baseline=bool(mode=='baseline' and mid-pre==0 and post-mid==2048 and d==dict(device=0,host=0,storage=2048) and z['output']==w['output'])
r.update(hint_reply=h,poll=ready,arrival_offset_ms=(z['start_ns']-t0)/1e6,prearrival_check_precedes=prearrival_done<z['start_ns'],prearrival_delta=mid-pre,arrival_delta=post-mid,return_req=z,ready_events=readiness,verdict='positive' if positive else 'baseline' if baseline else 'not_confirmed')
(p/'fixed-result.json').write_text(json.dumps(r,indent=2))
print('fixed result',r['verdict'],'arr_offset',r['arrival_offset_ms'],'TTFT',z['ttft_ms'],'prearrival delta',mid-pre,'return delta',post-mid,'details',d,flush=True)
