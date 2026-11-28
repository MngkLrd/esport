import unittest
from esports_quant.core import Engine,Config,Market,Book

class RankingTest(unittest.TestCase):
    def setup_engine(self,**kwargs):
        c=Config(**dict(bank=100,stake=5,delay=0,max_event=.2,max_exposure=.2,rank_window=.25,rank_reserve=.25,rank_high=.65,min_signal=.04,lookback=4,**kwargs))
        markets=[Market(x,x,x,'CS2','map',x,x) for x in ('a','b','c','d','e')]
        e=Engine(markets,c,portfolio_mode='shared',policy={'strategy':'momentum'})
        return e,e.portfolios[0]
    def book(self,t,mid=.5,depth=1000): return Book({round(mid-.005,6):depth},{round(mid+.005,6):depth},t,t,True)
    def prepare(self,e,p,a,score,t=1):
        e.books[a]=self.book(t); e.offer(p,a,t,'momentum',score,score)
    def test_strong_first_when_capital_limited(self):
        for order in [('a','b'),('b','a')]:
            c=Config(bank=100,stake=5,max_event=.05,max_exposure=.05,rank_window=.25,rank_reserve=0,rank_high=.65)
            logs=[]; e=Engine([Market(x,x,x,'CS2','map',x,x) for x in order],c,logs.append,portfolio_mode='shared'); p=e.portfolios[0]
            for a in order: self.prepare(e,p,a,.5 if a=='a' else 1)
            e.tick(1.3)
            self.assertEqual(list(p.pending),['b']);self.assertEqual(p.reserved(),5)
            self.assertEqual(logs[0]['priority_tier'],'high')
    def test_reserve_preserved_across_windows(self):
        e,p=self.setup_engine()
        for a in ('a','b','c','d'): self.prepare(e,p,a,.4)
        e.tick(1.3); self.assertAlmostEqual(p.reserved(),15); self.assertEqual(p.entry_filters['priority_reserve'],1)
        self.prepare(e,p,'e',1,t=1.4);e.tick(1.7)
        self.assertAlmostEqual(p.reserved(),20);self.assertIn('e',p.pending)
    def test_stale_and_gap_and_disabled(self):
        e,p=self.setup_engine();self.prepare(e,p,'a',1);e.tick(3);self.assertFalse(p.pending)
        self.prepare(e,p,'b',1,t=3.1);e.invalidate(3.2);e.tick(3.5);self.assertFalse(p.pending)
        self.prepare(e,p,'c',1,t=3.6);e.set_policy({'events':['a'],'strategy':'momentum'});e.tick(4);self.assertFalse(p.pending)
    def test_latest_signal_withdrawn(self):
        e,p=self.setup_engine();self.prepare(e,p,'a',1);e.update('a',self.book(1.1),1.1);e.tick(1.3);self.assertFalse(p.pending)
    def test_actual_signals_ranked(self):
        c=Config(bank=100,stake=5,max_event=.05,max_exposure=.05,rank_window=.25,rank_reserve=0,lookback=4,min_signal=.04,delay=0)
        for order in [('a','b'),('b','a')]:
            e=Engine([Market(x,x,x,'CS2','map',x,x) for x in order],c,portfolio_mode='shared',policy={'strategy':'momentum'});p=e.portfolios[0]
            for t in (1,2):
                for a in order:e.update(a,self.book(t,.4),t)
            for a in order:e.update(a,self.book(3,.445 if a=='a' else .5),3)
            self.assertFalse(p.pending);e.tick(3.3);self.assertEqual(list(p.pending),['b'])
    def test_invalid_config(self):
        for k,v in [('rank_window',-1),('rank_window',3),('rank_reserve',1),('rank_high',1.1)]:
            with self.assertRaises(ValueError): Config(**{k:v})
    def test_resolution_discards_candidate(self):
        e,p=self.setup_engine();self.prepare(e,p,'a',1);e.resolve('a','a',1.1);e.tick(1.3);self.assertFalse(p.pending)
    def test_cost_and_depth_rank(self):
        e,p=self.setup_engine(); b=self.book(1)
        self.assertIsNotNone(e.priority(p,'a',b,.8,.8))
        self.assertIsNone(e.priority(p,'a',Book({.49:1},{.51:1000},1,1,True),.8,.8))
        wide=Book({.48:1000},{.52:1000},1,1,True)
        self.assertGreater(e.priority(p,'a',b,.8,.8),e.priority(p,'a',wide,.8,.8))
