import json, random, tempfile, time, unittest, subprocess, sys
from pathlib import Path
from esports_quant.core import Book, Config, Engine, Market, walk
from esports_quant.feed import Decoder, timestamp
from esports_quant.__main__ import demo, run_record
from esports_quant.webui import Dashboard

class Audit(unittest.TestCase):
    def setUp(self):
        self.cfg=Config(depth_haircut=1,delay=0,slippage=0,max_event=.2)
        self.m=Market('a','e','m','CS2','map','Demo','A')
        self.e=Engine([self.m],self.cfg); self.p=self.e.portfolios[0]
    def book(self,t,bids=None,asks=None):
        return Book({.49:100} if bids is None else bids,{.5:100} if asks is None else asks,t,t,True)
    def entry(self):
        self.p.enter('a',self.book(1),1,'test'); self.e.update('a',self.book(1),1)
        self.assertIn('a',self.p.pos)
    def test_crossed_cannot_sell(self):
        self.entry(); self.p.exit('a',2,'test'); self.e.update('a',self.book(2,{.8:100},{.5:100}),2)
        self.assertIn('a',self.p.pos); self.assertAlmostEqual(self.p.cash,95,places=5)
    def test_no_exit_depth_at_execution_does_not_cancel_submitted_buy(self):
        self.p.enter('a',self.book(1),1,'test'); self.e.update('a',self.book(2,{.49:1}),2)
        self.assertIn("a",self.p.pos); self.assertAlmostEqual(self.p.cash,95,places=5); self.assertEqual(self.p.pending["a"].side,"sell")
    def test_no_reset_after_disappearance(self):
        self.entry(); self.p.exit('a',2,'test'); self.e.update('a',self.book(2,{.49:2}),2)
        q=self.p.pos['a'].qty; self.e.update('a',self.book(5,{}),5); self.e.update('a',self.book(8,{.49:2}),8)
        self.assertAlmostEqual(q,self.p.pos['a'].qty)
    def test_no_reset_after_gap(self):
        self.entry(); self.p.exit('a',2,'test'); self.e.update('a',self.book(2,{.49:2}),2); q=self.p.pos['a'].qty
        self.e.invalidate(3); self.e.update('a',self.book(5,{.49:2}),5); self.assertAlmostEqual(q,self.p.pos['a'].qty)
    def test_bad_values_and_timestamps(self):
        for n in (float('nan'),float('inf'),-1,0):
            b=self.book(1,{.49:n}); self.assertFalse(b.valid()); self.assertEqual(walk(b,'sell',.05,self.cfg,qty=3)[0],0)
        self.assertIsNone(timestamp('NaN')); self.assertIsNone(timestamp('inf'))
    def test_missing_delta_timestamp_does_not_refresh_source(self):
        d=Decoder(); list(d.decode({'event_type':'book','asset_id':'a','timestamp':100,'bids':[{'price':'.49','size':'100'}],'asks':[{'price':'.5','size':'100'}]},100))
        r=list(d.decode({'event_type':'price_change','price_changes':[{'asset_id':'a','price':'.49','size':'2','side':'BUY'}]},110))[0]
        self.assertEqual(r['source'],100)
    def test_bad_delta_not_zero(self):
        d=Decoder(); list(d.decode({'event_type':'book','asset_id':'a','bids':[{'price':'.49','size':'100'}],'asks':[{'price':'.5','size':'100'}]},1))
        self.assertFalse(list(d.decode({'event_type':'price_change','price_changes':[{'asset_id':'a','price':'.49','size':'garbage','side':'BUY'}]},2)))
        self.assertEqual(d.books['a'].bids[.49],100)
    def test_duplicate_conflicting_resolution(self):
        log=[]; m2=Market('b','e','m','CS2','map','Demo','B'); e=Engine([self.m,m2],self.cfg,log.append)
        e.resolve('m','a',1); e.resolve('m','b',2); self.assertEqual(e.resolution_winners['m'],'a'); self.assertEqual(log[-1]['type'],'conflicting_resolution')
    def test_no_future_or_old_book(self):
        self.e.update('a',self.book(5),5); self.e.update('a',self.book(3),3); self.assertEqual(self.e.books['a'].t,5)
    def test_same_time_no_signal_inflation(self):
        for _ in range(100): self.e.update('a',self.book(1),1)
        self.assertEqual(len(self.e.hist['a']),1)
    def test_report_open_and_cash(self):
        self.entry(); self.p.exit('a',2,'test'); self.e.update('a',self.book(2,{.49:2}),2); r=self.e.report()['strategies'][0]
        self.assertEqual(len(r['positions']),1); self.assertEqual(len(r['orders']),1); self.assertEqual(r['accounting_error'],0); self.assertEqual(r['unclosed_exit_ages_s'],[0])
    def test_random_accounting_invariants(self):
        for seed in range(12):
            ms,records=demo(seed,180); cfg=Config(bank=100,stake=5,depth_haircut=.5,delay=seed%5,slippage=.002); e=Engine(ms,cfg)
            for r in records:
                run_record(e,r)
                for p in e.portfolios:
                    self.assertGreaterEqual(p.cash,-1e-8); self.assertLessEqual(p.reserved(),p.cash+1e-8)
                    self.assertAlmostEqual(p.cash+sum(x.cost for x in p.pos.values()),cfg.bank+p.realized,places=7)
                    self.assertLessEqual(sum(x.cost for x in p.pos.values())+p.reserved(),cfg.bank*cfg.max_exposure+1e-7)
            self.assertTrue(all(not p.pos and not p.pending for p in e.portfolios))
    def test_demo_duration_and_replay_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            app=Dashboard(tmp); app.start({'mode':'demo','seconds':12,'games':['CS2'],'config':{'bank':250,'stake':9}})
            for _ in range(300):
                s=app.snapshot()
                if s['status'] in ('finished','error'): break
                time.sleep(.01)
            self.assertEqual(s['status'],'finished'); self.assertEqual(s['book_updates'],24)
            tape=Path(tmp)/s['run_id']/'tape.jsonl'; out=Path(tmp)/'replay'
            subprocess.run([sys.executable,'-m','esports_quant','--out',str(out),'replay',str(tape)],check=True,capture_output=True)
            report=json.loads(next(out.glob('*/report.json')).read_text()); self.assertEqual(report['config']['bank'],250); self.assertEqual(report['strategies'],s['report']['strategies'])
if __name__=='__main__': unittest.main()
