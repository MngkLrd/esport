import asyncio, json, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from esports_quant.feed import parse_events, discover, discovery_tags, GAMES
from esports_quant.core import Engine, Config, Market, Book, validate_policy
from esports_quant.webui import Dashboard
from esports_quant.__main__ import run_record

def event(i,title,typ='moneyline',outcomes=('A','B')):
    return {'id':str(i),'title':title,'live':True,'markets':[{'question':title,'sportsMarketType':typ,'conditionId':f'm{i}','clobTokenIds':[f'{i}-{j}' for j in range(len(outcomes))],'outcomes':list(outcomes),'feeSchedule':{'rate':.03,'exponent':1}}]}

class MultiSport(unittest.TestCase):
    def test_disciplines_and_filters(self):
        titles=['Counter-Strike: A vs B','League of Legends: A vs B','Dota 2: A vs B','Valorant: A vs B','Premier League: A vs B','NBA: A vs B','ATP: A vs B','NHL: A vs B']
        events=[event(i,t) for i,t in enumerate(titles)]
        self.assertEqual({m.game for m in parse_events(events)},set(GAMES))
        self.assertEqual(len(parse_events(events)),16)
        self.assertTrue(all(m.fee_rate==.03 for m in parse_events(events)))
        with patch('esports_quant.feed._event_page',return_value=(events,None)):
            self.assertEqual({m.game for m in discover(games=['Valorant','Tennis'])},{'Valorant','Tennis'})
        self.assertIn('lol',discovery_tags(['LoL'])); self.assertIn('vct',discovery_tags(['Valorant']))
    def test_reject_props_three_way_and_non_sport(self):
        self.assertEqual(parse_events([event(1,'NBA: A vs B - Total points','totals'),event(2,'Premier League: A vs B',outcomes=('A','Draw','B')),event(3,'Will streamer get haircut?')]),[])
    def test_shared_bank_and_policy(self):
        ms=[Market('a','1','m','CS2','map','A','A'),Market('b','2','n','LoL','map','B','B')]
        e=Engine(ms,Config(bank=200,stake=5,delay=0,lookback=4,min_signal=.02),portfolio_mode='shared',policy={'strategy':'momentum','events':['1']})
        p=e.portfolios[0]; self.assertEqual(p.cash,200); self.assertEqual(len(e.portfolios),1)
        self.assertEqual(e.selected('2'),()); self.assertEqual(e.selected('1'),('momentum',))
        for t,mid in [(1,.4),(2,.43),(3,.47),(4,.47)]:
            e.update('a',Book({mid-.005:1000},{mid+.005:1000},t,t,True),t)
        self.assertTrue('a' in p.pos or 'a' in p.pending)
        old=p.cash; run_record(e,{'type':'policy','t':e.t,'policy':{'strategy':'reversal','events':['2'],'overrides':{'2':'imbalance'}}})
        self.assertEqual(p.cash,old); self.assertEqual(e.selected('1'),()); self.assertEqual(e.selected('2'),('imbalance',)); self.assertEqual(len(e.hist['a']),0)
        self.assertTrue('a' in p.pos or 'a' in p.pending)
        self.assertEqual(e.report()['portfolio_mode'],'shared')
    def test_policy_validation(self):
        for p in ({'events':'1'},{'strategy':'invalid'},{'events':['missing']},{'overrides':{'1':'bad'}}):
            with self.assertRaises(ValueError): validate_policy(p,{'1'})
    def test_live_policy_and_tape(self):
        ms=[Market('a','1','m','Valorant','map','A','A'),Market('b','1','m','Valorant','map','A','B')]
        async def mock_stream(ms,secs,handle,**kwargs):
            while True:
                t=time.time();handle({'type':'book','asset':'a','t':t,'source':t,'bids':[[.49,100]],'asks':[[.51,100]]});await asyncio.sleep(.02)
        with tempfile.TemporaryDirectory() as td,patch('esports_quant.webui.discover',return_value=ms),patch('esports_quant.webui.stream',mock_stream):
            app=Dashboard(td);self.assertEqual(len(app.scan({'mode':'live','games':['Valorant']})['markets']),2)
            app.start({'mode':'live','tracking':'full','games':['Valorant'],'portfolio_mode':'shared','config':{'bank':250}})
            for _ in range(100):
                if app.snapshot()['status']=='running':break
                time.sleep(.02)
            app.control({'strategy':'reversal','events':[]})
            for _ in range(100):
                if app.snapshot()['policy']['events']==[]:break
                time.sleep(.02)
            self.assertEqual(app.snapshot()['policy']['events'],[]);app.stop()
            for _ in range(100):
                if app.snapshot()['status']=='stopped':break
                time.sleep(.02)
            s=app.snapshot();self.assertEqual(s['status'],'stopped');self.assertEqual(s['report']['strategies'][0]['cash'],250)
            rows=[json.loads(x) for x in (Path(td)/s['run_id']/'tape.jsonl').read_text().splitlines()]
            self.assertEqual(rows[0]['portfolio_mode'],'shared');self.assertTrue(any(r['type']=='policy' and r['policy']['events']==[] for r in rows))
            e=Engine([Market(**m) for m in rows[0]['markets']],Config(**rows[0]['config']),portfolio_mode=rows[0]['portfolio_mode'],policy=rows[0]['policy'])
            for r in rows[1:]:run_record(e,r)
            self.assertEqual(e.report()['policy'],s['report']['policy']);self.assertEqual(e.report()['strategies'],s['report']['strategies'])
