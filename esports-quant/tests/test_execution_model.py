import unittest
from unittest.mock import patch
from esports_quant.core import Book,Config,Engine,Market
from esports_quant.feed import parse_events,discover

class ExecutionModel(unittest.TestCase):
    def setUp(self):
        self.m=Market('a','e','m','CS2','map','Demo','A',min_size=5)
        self.c=Config(depth_haircut=1,delay=3,slippage=.002,max_event=.2,hold=100,cooldown=0,lookback=4,min_signal=.02,loss_limit=.9)
        self.e=Engine([self.m],self.c); self.p=self.e.portfolios[0]
    def book(self,t,bid=.49,ask=.5,depth=100):
        return Book({bid:depth} if bid else {},{ask:depth} if ask else {},t,t,True)
    def test_delayed_entry_rechecks_spread_before_fill(self):
        self.p.enter('a',self.book(1),1,'test')
        self.assertIn('a',self.p.pending)
        self.e.update('a',Book({.45:1000},{.51:1000},4,4,True),4)
        self.assertNotIn('a',self.p.pos)
        self.assertNotIn('a',self.p.pending)
        self.assertEqual(self.p.entry_filters['execution_guard'],1)
        self.assertEqual(self.p.rejects,1)

    def test_take_profit_is_capped_by_available_binary_upside(self):
        p=self.p
        p.pos['a']=__import__('esports_quant.core',fromlist=['Position']).Position('a',10,9.5,0,'manual')
        p.position_pnl['a']=0.
        self.e.update('a',Book({.98:100},{.99:100},1,1,True),1)
        self.assertNotIn('a',p.pending)
        self.e.update('a',Book({.995:100},{.999:100},2,2,True),2)
        self.assertEqual(p.pending['a'].side,'sell')
        self.assertEqual(p.pending['a'].reason,'take')

    def test_entry_with_no_positive_binary_upside_is_rejected(self):
        market=Market('a','e','m','CS2','map','Demo','A',min_size=1)
        e=Engine([market],Config(bank=100,stake=10,delay=3,depth_haircut=1,max_event=.2,cooldown=0))
        p=e.portfolios[0]
        p.enter('a',Book({.998:100},{.999:100},1,1,True),1,'test')
        self.assertNotIn('a',p.pending)
        self.assertEqual(p.entry_filters['no_upside'],1)

    def test_submitted_buy_can_partially_fill_below_order_minimum(self):
        self.p.enter('a',self.book(1),1,'test'); self.e.update('a',self.book(4,depth=2),4)
        self.assertAlmostEqual(self.p.pos['a'].qty,2)
        self.assertGreater(self.p.cash,98)
    def test_risk_halt_does_not_retroactively_cancel_delayed_buy(self):
        self.p.enter('a',self.book(1),1,'test'); self.p.halted=True
        self.e.update('a',self.book(4),4)
        self.assertIn('a',self.p.pos); self.assertEqual(self.p.pending['a'].side,'sell')
    def test_gap_and_expiry_count_unknown_not_rejected(self):
        self.p.enter('a',self.book(1),1,'test'); self.e.invalidate(2)
        self.assertEqual(self.p.uncertain_entries,1); self.assertEqual(self.p.rejects,0)
        self.p.enter('a',self.book(3),3,'test'); self.e.tick(20)
        self.assertEqual(self.p.uncertain_entries,2)
    def test_reentry_needs_new_data_after_close(self):
        self.p.enter('a',self.book(1),1,'manual'); self.e.update('a',self.book(4),4)
        self.p.exit('a',4,'test'); self.e.update('a',self.book(5,.50,.51),5); self.e.update('a',self.book(6,.52,.53),6); self.e.update('a',self.book(7,.54,.55),7)
        self.assertNotIn('a',self.p.pos); self.assertNotIn('a',self.p.pending)
        self.e.update('a',self.book(8,.55,.56),8); self.e.update('a',self.book(9,.56,.57),9)
        self.assertNotIn('a',self.p.pending)
        self.e.update('a',self.book(10,.58,.59),10); self.assertIn('a',self.p.pending)
        self.e.update('a',self.book(13,.58,.59),13); self.assertEqual(self.p.entries,2)
        self.p.exit('a',14,'test'); self.e.update('a',self.book(17,.60,.61),17)
        self.assertEqual(self.p.round_trips,2); self.assertEqual(self.p.market_cycles['m'],2)
        self.assertAlmostEqual(self.p.cash-self.c.bank,self.p.realized)
        self.assertAlmostEqual(self.p.turnover_sell-self.p.turnover_buy-self.p.fees,self.p.realized)
        self.assertAlmostEqual(self.p.commission+self.p.slippage_cost,self.p.fees)
    def test_replenishment_does_not_double_count_new_high(self):
        p=Engine([self.m],Config(replenishment=1,depth_haircut=1)).portfolios[0]
        a='a'; key=('buy',.5)
        p.refresh_depth(a,self.book(1,depth=100)); p.depth_used[a][key]=20
        p.refresh_depth(a,self.book(2,depth=120)); self.assertEqual(p.depth_used[a][key],20)
        p.refresh_depth(a,self.book(3,depth=110)); p.refresh_depth(a,self.book(4,depth=120)); self.assertEqual(p.depth_used[a][key],10)
        p.refresh_depth(a,self.book(4,depth=150)); self.assertEqual(p.depth_used[a][key],10)
        p.last_depth.clear(); p.refresh_depth(a,self.book(5,depth=150)); self.assertEqual(p.depth_used[a][key],10)
    def test_reentry_does_not_use_pre_gap_history(self):
        self.e.update('a',self.book(1),1); self.e.update('a',self.book(2,.50,.51),2); self.e.update('a',self.book(10,.55,.56),10)
        self.assertEqual(len(self.e.hist['a']),1); self.assertFalse(self.p.pending)
    def test_unknown_buy_at_resolution(self):
        self.p.enter('a',self.book(1),1,'test'); self.e.resolve('m','a',2)
        self.assertEqual(self.p.uncertain_entries,1); self.assertFalse(self.p.pending)

class DiscoveryModel(unittest.TestCase):
    def event(self):
        return {'id':'1','title':'CS2: A vs B','live':True,'markets':[{'question':'Map 1 Winner','conditionId':'x','clobTokenIds':'["a","b"]','outcomes':'["A","B"]','feesEnabled':False,'feeSchedule':{'rate':.05}}]}
    def test_fee_disabled_overrides_schedule(self):
        self.assertEqual(parse_events([self.event()])[0].fee_rate,0)
    def test_explicit_unsupported_fee_exponent_not_guessed(self):
        e=self.event(); e['markets'][0].update(feesEnabled=True,feeSchedule={'rate':.05,'exponent':2})
        self.assertEqual(parse_events([e]),[])
    def test_event_live_not_equivalent_to_map_live(self):
        e=self.event(); self.assertEqual(parse_events([e])[0].live_scope,'event_only')
        e['markets'][0]['live']=False; self.assertEqual(parse_events([e]),[])
        self.assertFalse(parse_events([e],True)[0].live)
    def test_filters_before_limit(self):
        e=self.event(); m=e['markets'][0].copy(); m.update(question='Match Winner',conditionId='y',clobTokenIds='["c","d"]'); e['markets'].append(m)
        with patch('esports_quant.feed._event_page',return_value=([e],None)):
            self.assertEqual([x.kind for x in discover(limit=2,kinds=['match'])],['match','match'])
if __name__=='__main__': unittest.main()

class FurtherAudit(unittest.TestCase):
    def test_binary_scenario_exposure_not_independent(self):
        from esports_quant.core import Position
        ms=[Market(a,'event','m','CS2','map','Demo',a) for a in ('a','b')]
        p=Engine(ms,Config()).portfolios[0]
        p.pos={'a':Position('a',10,4,0),'b':Position('b',8,5,0)}
        self.assertEqual(p.scenario_exposure()['m'],{'open_cost':9,'reserved_buy':0,'binary_settlement_pnl_min':-1,'binary_settlement_pnl_max':1})
    def test_match_and_other_discipline_not_starved_by_map_limit(self):
        e=DiscoveryModel().event(); maps=e['markets']
        for i in range(10): maps.append(dict(maps[0],conditionId=f'm{i}',clobTokenIds=[f'a{i}',f'b{i}']))
        maps.append(dict(maps[0],question='Match Winner',conditionId='match',clobTokenIds=['c','d']))
        d=DiscoveryModel().event(); d.update(id='2',title='Dota 2: C vs D'); d['markets'][0].update(conditionId='dota',clobTokenIds=['e','f'])
        with patch('esports_quant.feed._event_page',return_value=([e,d],None)):
            result=discover(limit=6)
        self.assertEqual(len(result),6); self.assertEqual({(m.game,m.kind) for m in result},{('CS2','map'),('CS2','match'),('Dota 2','map')})
