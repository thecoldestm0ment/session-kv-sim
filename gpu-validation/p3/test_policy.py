import unittest
from overlay.policy import Policy
class PolicyTest(unittest.TestCase):
 def admit(self,p,key='a',free=2304,busy=False):return p.admit(key,2048,free,busy,1,2)
 def test_capacity(self):p=Policy();self.assertEqual(self.admit(p,free=2048),'capacity')
 def test_demand_busy(self):p=Policy();self.assertEqual(self.admit(p,busy=True),'demand_busy')
 def test_duplicate(self):p=Policy();self.admit(p);self.assertEqual(self.admit(p),'duplicate');self.assertEqual(self.admit(p,'b'),'busy')
 def test_cancel_drain(self):
  p=Policy();self.admit(p);self.assertEqual(p.cancel(),'cancel_pending');self.assertEqual(p.observe(2,False,False),'cancel_pending');self.assertEqual(self.admit(p,'c'),'busy');self.assertEqual(p.observe(2,True,True),'discarded');self.assertIsNone(p.ticket)
 def test_expiry_drain(self):
  p=Policy();self.admit(p);self.assertEqual(p.observe(3,False,False),'cancel_pending');self.assertEqual(p.observe(4,True,True),'discarded')
 def test_ready_match(self):
  p=Policy();self.admit(p);self.assertEqual(p.observe(2,True,True),'ready');self.assertEqual(p.demand('a'),'ready_match');self.assertIsNone(p.ticket)
 def test_mismatch(self):
  p=Policy();self.admit(p);p.observe(2,True,True);self.assertEqual(p.demand('b'),'ready_mismatch');self.assertIsNone(p.ticket)
 def test_demand_loading(self):
  p=Policy();self.admit(p);self.assertEqual(p.demand('b'),'cancel_pending');self.assertEqual(p.observe(2,False,False),'cancel_pending')
 def test_expired_ready(self):
  p=Policy();self.admit(p);p.observe(2,True,True);self.assertEqual(p.observe(3,True,True),'expired_ready');self.assertIsNone(p.ticket)
if __name__=='__main__':unittest.main()
