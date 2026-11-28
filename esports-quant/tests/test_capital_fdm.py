import unittest
from esports_quant.core import Book,Config,Engine,Market

class CapitalFDM(unittest.TestCase):
    def book(self,t,bid=.49,ask=.50): return Book({bid:1000},{ask:1000},t,t,True)
    def engine(self,**kwargs):
        c=Config(bank=1000,stake=10,delay=0,depth_haircut=1,max_event=.2,cooldown=0,**kwargs)
        return Engine([Market('a','e','m','CS2','map','Demo','A'),Market('b','e','m','CS2','map','Demo','B')],c,portfolio_mode='shared',policy={'strategy':'fdm'})
    def test_sizing_modes(self):
        for mode,score,expected in [('fixed',.9,10),('score',.5,15),('percent',.1,25)]:
            e=self.engine(sizing_mode=mode,stake_min=5,stake_max=25,stake_percent=2.5); p=e.portfolios[0]
            p.enter('a',self.book(1),1,'test',score=score); self.assertAlmostEqual(p.pending['a'].budget,expected)
    def test_high_cost_guard_rejects(self):
        e=self.engine(); p=e.portfolios[0]; p.enter('a',self.book(1,.035,.05),1,'test'); self.assertFalse(p.pending);self.assertEqual(p.cost_guard_rejects,1)
    def test_mark_vs_liquidation(self):
        e=self.engine();p=e.portfolios[0]; b=self.book(1);p.enter('a',b,1,'test');e.update('a',b,1)
        mark=p.mark;e.invalidate(2);self.assertAlmostEqual(p.market_equity({},2)[0],mark);self.assertEqual(p.market_equity({},2)[1],1);self.assertLess(p.equity({},2),mark);self.assertFalse(p.halted)
    def test_fdm_attempt_cap_and_no_concurrent_opposite(self):
        e=self.engine(fdm_attempts=1);p=e.portfolios[0]; b=self.book(1);p.enter('a',b,1,'fdm');p.enter('b',b,1,'fdm');self.assertNotIn('b',p.pending)
        e.update('a',b,1);p.exit('a',2,'test');e.update('a',self.book(2,.52,.53),2);self.assertEqual(p.fdm_entries['m'],1);p.enter('b',self.book(3),3,'fdm');self.assertFalse(p.pending)
    def test_fdm_first_profit_stops_market(self):
        e=self.engine(fdm_finish='first');p=e.portfolios[0];b=self.book(1);p.enter('a',b,1,'fdm');e.update('a',b,1);p.exit('a',2,'test');e.update('a',self.book(2,.59,.60),2);self.assertGreater(p.fdm_pnl['m'],0);p.enter('b',self.book(3),3,'fdm');self.assertFalse(p.pending)
    def test_fdm_causal_bounce(self):
        e=self.engine(lookback=8,min_signal=.04);p=e.portfolios[0]
        for t,mid in [(1,.65),(3,.60),(5,.55),(7,.57)]:e.update('a',self.book(t,mid-.005,mid+.005),t)
        self.assertIn('a',p.pending);self.assertEqual(p.pending['a'].reason,'fdm')
    def test_invalid_parameters(self):
        for x in [{'sizing_mode':'unknown'},{'sizing_mode':'score','stake_min':20,'stake_max':10},{'fdm_attempts':1.5},{'fdm_finish':'unknown'}]:
            with self.assertRaises(ValueError): Config(**x)
