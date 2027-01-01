"""Research-only TP1 bridge for pre-arrival residency, not native orchestration API."""
import functools,json,os,time,hashlib,traceback
from pathlib import Path
from array import array
from policy import Policy
from sglang.srt.mem_cache.base_prefix_cache import EvictParams
from sglang.srt.managers.req import Req
from sglang.srt.sampling.sampling_params import SamplingParams
from sglang.srt.managers.io_struct import SetInternalStateReqOutput
from sglang.srt.mem_cache.prefill_match import PrefixMatchMode
DIR=Path(os.environ['P3_CONTROL_DIR'])
def atomic(p,obj):
 tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(obj));tmp.replace(p)
def now():return time.monotonic()
def key(ids,n,salt=None):return (hashlib.sha256(json.dumps(list(ids[:n])).encode()).hexdigest(),n,salt)
class Controller:
 def __init__(self,s):self.s=s;self.p=Policy();self.desc=None;self.ticket_id=None;self.last=None
 @property
 def cache(self):return self.s.tree_cache
 @property
 def linker(self):return self.cache.linker
 def log(self,event,**kw):
  row=dict(event=event,monotonic_ns=time.monotonic_ns(),ticket_id=self.ticket_id,**kw)
  with (DIR/'events.jsonl').open('a') as f:f.write(json.dumps(row)+'\n')
 def status(self):
  t=self.p.ticket
  return dict(phase=t.phase if t else 'none',last=self.last,free=self.cache.token_to_kv_pool_allocator.available_size(),native_pending=len(self.linker.prefetches),ticket_id=self.ticket_id)
 def poll(self):
  t=self.p.ticket
  if not t:return self.status()
  h=self.desc.cache_request_handle
  # Cancel on expiration *before* processing finished Future, preventing publication.
  if t.phase=='loading' and now()>=t.expires:
   self.p.cancel();self.linker._cancel_prefetch(h,reason='p3_expired')
   self.log('expiry_cancel')
  self.cache.check_hicache_events()
  done=h not in self.linker.prefetches
  n=int(self.cache.prefetch_loaded_tokens_by_reqid.get(h,0))
  verdict=self.p.observe(now(),done,n==t.key[1])
  if verdict=='ready' and self.last!='ready':
   # A native publication means data landed. Explicit PROBE proves radix/GPU prefix
   # match before any real generate. No model forward, no Req waiting queue insertion.
   self.desc.init_next_round_input(self.cache,match_mode=PrefixMatchMode.PROBE)
   self.log('native_ready',loaded_tokens=n,matched_device_tokens=self.desc.prefix_len,free=self.cache.token_to_kv_pool_allocator.available_size())
   if self.desc.prefix_len!=t.key[1]:
    self.p.cancel();verdict='publish_mismatch'
   self.cache.pop_prefetch_loaded_span(h)
   self.linker.release_request(h)
  if self.p.ticket is None:
   # Native cancel/discard is drained before ticket release.
   self.cache.pop_prefetch_loaded_span(h);self.linker.release_request(h)
   self.log('retired',verdict=verdict,free=self.cache.token_to_kv_pool_allocator.available_size())
   self.desc=None
  self.last=verdict
  return self.status()
 def admit(self,c):
  self.poll()
  ids=c['ids'];n=(len(ids)-1)//self.cache.page_size*self.cache.page_size
  if not (1<=c['id']<=10000 and isinstance(ids,list) and all(type(v)==int and 0<=v<100000 for v in ids) and 0<n<=2048 and 0<c['ttl']<=5):return dict(error='invalid')
  k=key(ids,n,c.get('salt'))
  # Existing live requests, external lookup/read/offload: no speculative work.
  busy=any(len(q) for q in self.s.request_lists().values()) or bool(self.linker.prefetches or self.linker.pending_offloads)
  free=self.cache.token_to_kv_pool_allocator.available_size()
  arm=os.environ['POLICY_ARM']
  # P1 DRAM restore-JIT minus recomputation cost proxy; fixed BEFORE all P4 cases.
  # Not a prediction of future arrival or of overlap. Deliberately counter-test 1K.
  gain={1024:-46.8,2048:99.5}.get(n)
  hard_ok=(self.p.ticket is None and not busy and free>=n+self.p.reserve)
  discretionary='no_hint' if arm=='jit' else ('cost_proxy' if gain is None or gain<=0 else 'headroom') if arm=='select' and ((gain is None or gain<=0) or free-n<1088) else None
  if discretionary and hard_ok:
   self.log('policy_skip',arm=arm,reason=discretionary,free=free,n=n,gain_proxy_ms=gain,remaining=free-n)
   return dict(outcome=discretionary,**self.status())
  if arm=='jit':return dict(outcome='no_hint',**self.status())
  outcome=self.p.admit(k,n,free,busy,now(),c['ttl'])
  if outcome!='admitted':self.log('admission_reject',reason=outcome,free=free,busy=bool(busy));return dict(outcome=outcome,**self.status())
  self.ticket_id=c['id']
  self.desc=Req(rid=f'__p3hint_{c["id"]}',origin_input_text='',origin_input_ids=array('q',ids),sampling_params=SamplingParams(max_new_tokens=1,temperature=0),cache_salt=c.get('salt'))
  self.desc.init_next_round_input(self.cache,match_mode=PrefixMatchMode.PROBE)
  self.log('hint_received',known_prefix_tokens=n,known_hash=k[0],device_before=self.desc.prefix_len,free=free)
  if self.desc.prefix_len!=0:
   self.p.cancel();self.p.observe(now(),True,False);self.desc=None;return dict(outcome='prefix_already_resident',**self.status())
  self.linker.prefetch(self.desc)
  self.last='loading'
  self.log('native_started',native_pending=len(self.linker.prefetches),free=self.cache.token_to_kv_pool_allocator.available_size())
  return dict(outcome=outcome,**self.status())
 def cancel(self):
  if self.p.ticket:
   v=self.p.cancel()
   if v=='cancel_pending':self.linker._cancel_prefetch(self.desc.cache_request_handle,reason='p3_cancel')
   self.log('cancel',verdict=v)
   if self.p.ticket is None:self.desc=None
  return self.poll()
 def demand(self,r):
  if not self.p.ticket:return
  # Do not poll a pending future before cancellation; first real demand gets priority.
  t=self.p.ticket;n=t.key[1]
  ids=getattr(r,'input_ids',[]) or []
  k=key(ids,n,getattr(r,'cache_salt',None)) if len(ids)>=n else None
  verdict=self.p.demand(k)
  self.log('demand_arrival',verdict=verdict,rid=r.rid,match=k==t.key)
  if verdict=='cancel_pending':self.linker._cancel_prefetch(self.desc.cache_request_handle,reason='p3_demand')
  elif self.p.ticket is None:self.desc=None

def install(cls):
 old=cls.set_internal_state;gen=cls.handle_generate_request;events=cls._process_hicache_events
 @functools.wraps(old)
 def control(self,recv):
  if set(recv.server_args)!= {'p3_control'}:return old(self,recv)
  result={}
  try:
   c=json.loads((DIR/'command.json').read_text())
   if not hasattr(self,'_p3_controller'):self._p3_controller=Controller(self)
   q=self._p3_controller
   if c['op']=='hint':result=q.admit(c)
   elif c['op']=='setup_headroom':
    # Fixture only, BEFORE hint timing, IDENTICAL across all arms. Evict idle L1 pages;
    # whole radix nodes can overshoot. Record actual free slots, not just target.
    old=q.status();goal=int(c['target'])
    assert 0<=goal<=8192 and old['phase']=='none' and old['native_pending']==0
    if old['free']<goal:q.cache.evict(EvictParams(num_tokens=goal-old['free']))
    result=dict(before=old['free'],goal=goal,**q.status())
   elif c['op']=='poll':result=q.poll()
   elif c['op']=='cancel':result=q.cancel()
   else:raise ValueError('invalid command')
   result['server_monotonic_ns']=time.monotonic_ns()
   atomic(DIR/'reply.json',result)
   return SetInternalStateReqOutput(updated=True)
  except Exception as e:
   atomic(DIR/'reply.json',dict(error=str(e),traceback=traceback.format_exc()));return SetInternalStateReqOutput(updated=False)
 @functools.wraps(gen)
 def demand(self,recv,*a,**kw):
  if hasattr(self,'_p3_controller'): self._p3_controller.demand(recv)
  return gen(self,recv,*a,**kw)
 @functools.wraps(events)
 def poll_events(self,*a,**kw):
  if hasattr(self,'_p3_controller') and self._p3_controller.p.ticket:
   # Native polling is performed by q.poll; original remains necessary for scheduling.
   self._p3_controller.poll()
  return events(self,*a,**kw)
 cls.set_internal_state=control;cls.handle_generate_request=demand;cls._process_hicache_events=poll_events
