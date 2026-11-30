import unittest
from esports_quant.core import Book,Config,Engine,Market

class CapitalFDM(unittest.TestCase):
    def book(self,t,bid=.49,ask=.50): return Book({bid:1000},{ask:1000},t,t,True)
    def engine(self,**kwargs):
        c=Config(bank=1000,stake=10,delay=0,depth_haircut=1,max_event=.2,cooldown=0,**kwargs)
        return Engine([Market('a','e','m','CS2','map','Demo','A'),Market('b','e','m','CS2','map','Demo','B')],c,portfolio_mode='shared',policy={'strategy':'fdm'})
    def test_stale_position_blocks_new_entries(self):
        ms=[Market('a','e1','m1','CS2','map','A','A'),Market('b','e2','m2','CS2','map','B','B')]
        e=Engine(ms,Config(bank=100,stake=10,delay=0,depth_haircut=1,max_event=.2,max_exposure=.2),portfolio_mode='shared')
        p=e.portfolios[0]; b=self.book(1)
        p.enter('a',b,1,'test'); e.update('a',b,1)
        self.assertIn('a',p.pos); self.assertFalse(p.data_guard)
        e.invalidate(2)
        self.assertTrue(p.data_guard); self.assertFalse(p.halted)
        p.enter('b',self.book(3),3,'test')
        self.assertNotIn('b',p.pending)
        self.assertEqual(p.entry_filters['data_guard'],1)

    def test_loss_limit_is_not_disabled_by_another_stale_position(self):
        ms=[Market('a','e1','m1','CS2','map','A','A'),Market('b','e2','m2','CS2','map','B','B')]
        c=Config(bank=100,stake=10,delay=0,depth_haircut=1,max_event=.2,max_exposure=.2,loss_limit=.1)
        e=Engine(ms,c,portfolio_mode='shared'); p=e.portfolios[0]; good=self.book(1)
        for a in ('a','b'):
            p.enter(a,good,1,'test'); e.update(a,good,1)
        self.assertEqual(len(p.pos),2)
        e.invalidate(2)
        self.assertTrue(p.data_guard)
        e.update('b',Book({.01:1000},{.02:1000},3,3,True),3)
        self.assertTrue(p.halted)
        self.assertTrue(p.data_guard)
        self.assertLessEqual(p.risk_equity,90+1e-8)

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

    def test_fdm_defaults_are_bounded_and_de_risk_after_each_attempt(self):
        defaults=Config()
        self.assertEqual(defaults.fdm_attempts,3)
        self.assertEqual(defaults.fdm_finish,'first')
        self.assertAlmostEqual(defaults.fdm_attempt_decay,.8)
        with self.assertRaises(ValueError): Config(fdm_attempts=4)
        with self.assertRaises(ValueError): Config(fdm_attempt_decay=0)
        with self.assertRaises(ValueError): Config(fdm_attempt_decay=1.01)

    def test_fdm_attempt_stake_decays_without_martingale(self):
        e=self.engine(fdm_attempts=3,fdm_attempt_decay=.8,fdm_finish='continuous',sizing_mode='score',stake_min=5,stake_max=25)
        p=e.portfolios[0]; flat=self.book(1)
        p.enter('a',flat,1,'fdm',score=0)
        self.assertAlmostEqual(p.pending['a'].budget,5)
        e.update('a',flat,1)
        first_cost=p.pos['a'].cost
        p.exit('a',2,'test'); e.update('a',self.book(2,.40,.41),2)
        self.assertLess(p.fdm_pnl['m'],0)
        p.enter('b',self.book(3),3,'fdm',score=1)
        self.assertLessEqual(p.pending['b'].budget,first_cost*.8+1e-8)
        e.update('b',self.book(3),3)
        second_cost=p.pos['b'].cost
        p.exit('b',4,'test'); e.update('b',self.book(4,.40,.41),4)
        p.enter('a',self.book(5),5,'fdm',score=1)
        self.assertLessEqual(p.pending['a'].budget,second_cost*.8+1e-8)

    def test_fdm_attempt_limit_rejects_fourth_filled_entry(self):
        e=self.engine(fdm_attempts=3); p=e.portfolios[0]
        p.fdm_entries['m']=3
        p.enter('a',self.book(1),1,'fdm')
        self.assertNotIn('a',p.pending)
        self.assertEqual(p.entry_filters['fdm_attempt_cap'],1)

    def test_legacy_tape_config_preserves_old_fdm_semantics(self):
        c=Config.from_record({'bank':100,'stake':5})
        self.assertEqual(c.fdm_attempts,0)
        self.assertEqual(c.fdm_finish,'continuous')
        self.assertEqual(c.fdm_attempt_decay,1.0)
