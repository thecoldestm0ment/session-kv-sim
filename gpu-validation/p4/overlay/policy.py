"""Bounded, one-active-hint state machine. Native Future owns physical allocation.
Ready is ordinary radix residency, never a policy pin. State only retires after native drain.
"""
from dataclasses import dataclass
@dataclass
class Ticket:
 key:tuple
 expires:float
 phase:str='loading'
class Policy:
 def __init__(self,limit=2048,reserve=64):
  self.limit=limit;self.reserve=reserve;self.ticket=None
 def admit(self,key,n,free,busy,now,ttl):
  if self.ticket:
   return 'duplicate' if self.ticket.key==key else 'busy'
  if busy:return 'demand_busy'
  if n<=0 or n>self.limit or free<n+self.reserve:return 'capacity'
  self.ticket=Ticket(key,now+ttl);return 'admitted'
 def observe(self,now,done,success):
  t=self.ticket
  if not t:return 'none'
  if now>=t.expires and t.phase=='loading':t.phase='draining'
  if t.phase=='draining':
   if done:self.ticket=None;return 'discarded'
   return 'cancel_pending'
  if t.phase=='ready':
   if now>=t.expires:self.ticket=None;return 'expired_ready'
   return 'ready'
  if done:
   if success:t.phase='ready';return 'ready'
   self.ticket=None;return 'failed'
  return 'loading'
 def cancel(self):
  t=self.ticket
  if not t:return 'none'
  if t.phase=='ready':
   self.ticket=None;return 'released_ready'
  t.phase='draining';return 'cancel_pending'
 def demand(self,key):
  t=self.ticket
  if not t:return 'none'
  if t.phase=='ready':
   self.ticket=None;return 'ready_match' if key==t.key else 'ready_mismatch'
  return self.cancel()
