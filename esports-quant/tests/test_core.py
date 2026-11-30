import unittest
from esports_quant.core import *
from esports_quant.feed import Decoder,parse_events
from esports_quant.mathmodels import mr12

class MathTest(unittest.TestCase):
    def test_fee(self): self.assertAlmostEqual(fee(100,.5,.05),1.25)
    def test_mr12(self):
        self.assertAlmostEqual(mr12(0,0,.5),.5)
        self.assertAlmostEqual(mr12(12,12,.5),.5)
        self.assertAlmostEqual(mr12(11,12,.5),.25)
        self.assertAlmostEqual(mr12(4,8,.55)+mr12(8,4,.45),1)
    def test_book_walk(self):
        c=Config(depth_haircut=1,slippage=0); b=Book({.29:100},{.30:50,.31:100,.32:150},1,None,True)
        q,cost,f=walk(b,'buy',.05,c,budget=100)
        self.assertAlmostEqual(q,300); self.assertAlmostEqual(cost,94+f)
        self.assertAlmostEqual(f,3.2265)
    def test_no_phantom_depth(self):
        c=Config(depth_haircut=.25); b=Book({.5:4},{},1,None,True)
        used={}; self.assertEqual(walk(b,'sell',.05,c,qty=5,consume=used)[0],1)
        self.assertEqual(walk(b,'sell',.05,c,qty=5,consume=used)[0],0)

class PortfolioTest(unittest.TestCase):
    def setUp(self):
        self.c=Config(depth_haircut=1,delay=3,slippage=0); self.m=Market('a','event','condition','CS2','map','A','A'); self.b=lambda t,depth=100:Book({.49:depth} if depth else {},{.5:100},t,t,True)
        self.e=Engine([self.m],self.c); self.p=self.e.portfolios[0]
    def entry(self):
        self.p.enter('a',self.b(1),1,'test'); self.e.update('a',self.b(2),2)
        self.assertFalse(self.p.pos); self.e.update('a',self.b(4),4); self.assertIn('a',self.p.pos)
    def test_delay_and_cash(self):
        self.entry(); self.assertAlmostEqual(self.p.cash,95,places=5)
        self.assertAlmostEqual(self.p.pos['a'].cost,5,places=5)
    def test_partial_exit_and_retry(self):
        self.entry(); self.p.exit('a',5,'test'); self.e.update('a',self.b(8,2),8)
        self.assertIn('a',self.p.pos); self.assertEqual(self.p.partial_exits,1)
        self.e.update('a',self.b(11,0),11); self.assertEqual(self.p.failed_exits,1)
        self.e.update('a',self.b(14),14); self.assertNotIn('a',self.p.pos); self.assertEqual(self.p.close_lat,[9])
    def test_stale_blocks_execution(self):
        self.p.enter('a',self.b(1),1,'test'); self.e.update('a',Book({.49:100},{.5:100},4,0,True),4)
        # Four seconds old is acceptable with default stale=5. Explicit stale book next case.
        self.e=Engine([self.m],self.c); self.p=self.e.portfolios[0]
        self.p.enter('a',self.b(10),10,'test'); self.e.update('a',Book({.49:100},{.5:100},13,1,True),13)
        self.assertFalse(self.p.pos)
    def test_gap_cancels_pending_not_position(self):
        self.p.enter('a',self.b(1),1,'test'); self.e.invalidate(2); self.assertFalse(self.p.pending)
        self.entry_after_gap()
    def entry_after_gap(self):
        self.p.enter('a',self.b(5),5,'test'); self.e.update('a',self.b(8),8); self.assertIn('a',self.p.pos)
        self.e.invalidate(9); self.assertIn('a',self.p.pos)
    def test_resolution(self):
        self.entry(); q=self.p.pos['a'].qty; cash_before=self.p.cash; self.e.resolve('condition','a',5)
        self.assertAlmostEqual(self.p.cash,cash_before+q,places=7); self.assertFalse(self.p.pos)
        self.e.resolve('condition','a',6); self.assertAlmostEqual(self.p.cash,cash_before+q,places=7)
    def test_event_cap_includes_pending(self):
        m2=Market('b','event','condition','CS2','map','B','B'); e=Engine([self.m,m2],self.c); p=e.portfolios[0]
        p.enter('a',self.b(1),1,'test'); p.enter('b',self.b(1),1,'test'); self.assertEqual(len(p.pending),1)
    def test_unknown_resolution_keeps_open(self):
        self.entry(); self.e.resolve('condition','?',5); self.assertIn('a',self.p.pos)
    def test_halt_prevents_entry(self):
        self.p.cash=89; self.p.risk({},1); self.assertTrue(self.p.halted); self.p.enter('a',self.b(1),1,'test'); self.assertFalse(self.p.pending)

class FeedTest(unittest.TestCase):
    def test_snapshot_then_delta(self):
        d=Decoder(); change={'event_type':'price_change','price_changes':[{'asset_id':'a','price':'.4','size':'0','side':'BUY'}]}
        self.assertEqual(list(d.decode(change,1)),[])
        r=list(d.decode({'event_type':'book','asset_id':'a','bids':[{'price':'.4','size':'100'}],'asks':[{'price':'.5','size':'100'}]},2))[0]; self.assertEqual(r['bids'],[(.4,100)])
        r=list(d.decode(change,3))[0]; self.assertEqual(r['bids'],[])
    def test_discovery(self):
        e={'id':'e','title':'CS2: A vs B','live':True,'markets':[{'question':'Map 1 Winner','conditionId':'x','clobTokenIds':'["a","b"]','outcomes':'["A","B"]','feesEnabled':False}]}
        r=parse_events([e]); self.assertEqual(len(r),2); self.assertEqual(r[0].kind,'map'); self.assertEqual(r[0].fee_rate,0)
        e['live']=False; self.assertEqual(parse_events([e]),[]); self.assertFalse(parse_events([e],True)[0].live)

if __name__=='__main__': unittest.main()
