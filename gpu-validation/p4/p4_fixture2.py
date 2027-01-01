import hashlib,json,random,sys,time,csv,os
from pathlib import Path
from urllib.request import urlopen,Request
mode,seed,case,port,run=sys.argv[1:];seed=int(seed);p=Path(run);c=p/'control';base='http://127.0.0.1:'+port;log=p/'requests.jsonl'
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
from concurrent.futures import ThreadPoolExecutor
cases={'wide_hit':(2048,4096,'hit'),'tight_hit':(2048,0,'hit'),'wide_wrong':(2048,4096,'wrong'),'tight_wrong':(2048,0,'wrong'),'tight_overlap':(2048,0,'overlap'),'wide_smallhit':(1024,4096,'hit')}
n,goal,kind=cases[case]
A=ids(9,n);prior=gen('prior_A',A);time.sleep(1.0)
hot=gen('prior_hot',A)
assert prior['meta']['cached_tokens']==0 and hot['meta']['cached_tokens']==n
resume=A+prior['output']+[9000]
bank=[ids(i,2816) for i in range(3)]
other=bank[0][:1024]+[9876] # true previously used B prefix, new final suffix
wrong=ids(13,1024) # not a future input exposed by the hint
def pressure(tag):
 for i,b in enumerate(bank):gen(tag+'_fill'+str(i),b)
 time.sleep(1.4)
 return ctrl('poll')
def go_at(t, name, tokens):
 while (r:=t-time.monotonic_ns())>0:time.sleep(r/1e9)
 return gen(name,tokens)
pressure('warm')
# Warm the actual branch shapes in EVERY corresponding policy. Nonmeasured.
if kind=='overlap':
 with ThreadPoolExecutor(2) as ex:
  t=time.monotonic_ns()+50_000_000
  f=ex.submit(go_at,t,'warm_B',other);g=ex.submit(go_at,t+35_000_000,'warm_return',resume);wb=f.result();w=g.result()
else:
 if kind=='wrong':
  gen('warm_cold_shape',ids(14,1024))
 w=gen('warm_return',resume)
assert w['meta']['cached_tokens_details'].get('storage',0)==n,w
time.sleep(.8)
before=pressure('measure')
st=ctrl('setup_headroom',target=2112 if kind=='overlap' else goal)
assert st['phase']=='none' and st['native_pending']==0
assert st['free']>=n+64,st
assert (st['free']-n>=1088)==bool(goal),st
pre=ctr('measure_before')
# A common hint notification in ALL arms. Thread launches independently of RPC completion.
# Only prior known input IDs in the hint, never the following event, timestamp or suffix.
t0=time.monotonic_ns()+200_000_000
with ThreadPoolExecutor(3) as ex:
 if kind=='overlap':
  fs={'B':ex.submit(go_at,t0+30_000_000,'target_B',other),'A':ex.submit(go_at,t0+65_000_000,'target_A',resume)}
 else:
  fs={'C' if kind=='wrong' else 'A':ex.submit(go_at,t0+500_000_000,'target_C' if kind=='wrong' else 'target_A',wrong if kind=='wrong' else resume)}
 while (r:=t0-time.monotonic_ns())>0:time.sleep(r/1e9)
 h=ctrl('hint',id=1,ids=A,ttl=4)
 actual={k:f.result() for k,f in fs.items()}
time.sleep(.65);tail=ctrl('poll');post=ctr('measure_after')
evp=c/'events.jsonl'
ev=[json.loads(l) for l in evp.read_text().splitlines()] if evp.exists() else []
arr=min(x['start_ns'] for x in actual.values())
ready=[e for e in ev if e['event']=='native_ready']
events=dict(ready_before_first=bool(ready and ready[0]['monotonic_ns']<arr),admitted=h.get('outcome')=='admitted',reason=h.get('outcome'),native_starts=sum(e['event']=='native_started' for e in ev),cancel=sum(e['event']=='demand_arrival' and e.get('verdict')=='cancel_pending' for e in ev))
fields=dict(policy=mode,seed=seed,case=case,n=n,kind=kind,free=st['free'],before_setup_free=before['free'],prep_hashes=[(z['stage'],z['prompt_hash'],z['output']) for z in map(json.loads,log.read_text().splitlines()) if not z['stage'].startswith('target_')],hint_hash=hashlib.sha256(json.dumps(A).encode()).hexdigest(),hint=h,events=events,actual=actual,total_load_tokens=post-pre,t0_ns=t0,tail=tail,all_elapsed_ms=(max(x['first_ns'] for x in actual.values())-t0)/1e6,critical_demand_tokens=sum((x['meta'].get('cached_tokens_details') or {}).get('storage',0) for x in actual.values()))
(p/'result.json').write_text(json.dumps(fields,indent=2))
print(case,seed,mode,'free',st['free'],events,'total',post-pre,'real',[(k,round(v['ttft_ms'],2),v['meta'].get('cached_tokens_details'),round((v['start_ns']-t0)/1e6,2)) for k,v in actual.items()],flush=True)
