import asyncio,json,time,unittest,tempfile
from unittest.mock import patch
from esports_quant.core import Engine,Market,Config,Book
from esports_quant.feed import stream
from esports_quant.__main__ import run_record
from esports_quant.webui import Dashboard

def pair(k):
    return [Market(k+str(i),k,k,'CS2','map',k,str(i)) for i in range(2)]

class CatalogTest(unittest.TestCase):
    def test_rotate_and_keep_exposure(self):
        a,b,c=pair('a'),pair('b'),pair('c')
        e=Engine(a+b,Config(delay=0,depth_haircut=1),portfolio_mode='shared'); p=e.portfolios[0]
        book=Book({.49:100},{.50:100},1,1,True)
        p.enter('a0',book,1,'test'); e.update('a0',book,1)
        self.assertIn('a0',p.pos); cash=p.cash
        e.update('b0',book,1)
        r=e.catalog_plan(c,4,2); run_record(e,r)
        self.assertEqual(e.subscribed,{'a0','a1','c0','c1'}); self.assertEqual(e.entry_assets,{'c0','c1'})
        self.assertNotIn('b0',e.books); self.assertNotIn('b0',e.hist); self.assertEqual(p.cash,cash)
        e.resolve('a','a0',3); self.assertNotIn('a0',p.pos)
        run_record(e,e.catalog_plan(a+c,4,4)); self.assertEqual(e.subscribed,{'c0','c1'})
        self.assertEqual(p.summary(e.books,e.t)['accounting_error'],0)
    def test_empty_and_manual_policy(self):
        e=Engine([],Config(),portfolio_mode='shared'); r=e.catalog_plan(pair('b'),2,1); run_record(e,r)
        self.assertEqual(e.selected('b'),('momentum','reversal','imbalance'))
        e.set_policy({'events':['b']}); run_record(e,e.catalog_plan(pair('c'),2,2))
        self.assertEqual(e.selected('c'),()); self.assertEqual(e.policy['events'],['b'])
        self.assertEqual(e.report()['catalog']['observed_events'],2)
    def test_pending_entry_cancelled_if_missing(self):
        e=Engine(pair('a'),Config(delay=3,depth_haircut=1),portfolio_mode='shared');p=e.portfolios[0]
        b=Book({.49:100},{.50:100},1,1,True);p.enter('a0',b,1,'test');self.assertIn('a0',p.pending)
        run_record(e,e.catalog_plan(pair('b'),2,2));self.assertNotIn('a0',p.pending);self.assertEqual(p.uncertain_entries,1)
        run_record(e,e.catalog_plan(pair('b'),2,3));self.assertEqual(e.subscribed,{'b0','b1'})
    def test_partial_pair_not_added(self):
        e=Engine([],Config());run_record(e,e.catalog_plan(pair('a')[:1],2,1)); self.assertFalse(e.subscribed)
    def test_catalog_replay(self):
        e=Engine(pair('a'),Config());r=e.catalog_plan(pair('b'),2,1)
        copy=Engine(pair('a'),Config());run_record(e,r);run_record(copy,json.loads(json.dumps(r)))
        self.assertEqual(e.report(),copy.report())

class DynamicSocketTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_socket_rotate_no_reconnect(self):
        import websockets
        frames=[]; records=[]; e=Engine(pair('a'),Config()); calls=[]
        async def handler(ws):
            async for msg in ws:
                x=json.loads(msg);frames.append(x)
                if x.get('operation')=='unsubscribe':continue
                for a in x['assets_ids']:
                    await ws.send(json.dumps({'event_type':'book','asset_id':a,'timestamp':str(int(time.time()*1000)),'bids':[{'price':'.49','size':'100'}],'asks':[{'price':'.51','size':'100'}]}))
        def refresh():
            calls.append(1)
            if len(calls)==1: raise RuntimeError('test outage')
            return pair('b')
        def handle(r): records.append(r);run_record(e,r)
        async with websockets.serve(handler,'127.0.0.1',0) as server:
            with patch('esports_quant.feed.WS',f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}'):
                await stream(pair('a'),1.8,handle,refresh=refresh,plan=lambda m,t:e.catalog_plan(m,2,t),interval=.05)
        self.assertEqual(sum(f.get('type')=='market' for f in frames),1)
        self.assertIn({'assets_ids':['a0','a1'],'operation':'unsubscribe'},frames)
        self.assertTrue(any(f.get('operation')=='subscribe' and f['assets_ids']==['b0','b1'] for f in frames))
        self.assertTrue(any(r['type']=='book' and r['asset']=='b0' for r in records));self.assertEqual(e.report()['catalog']['errors'],1)
        self.assertEqual(e.subscribed,{'b0','b1'})
    async def test_empty_start_waits_for_matches(self):
        import websockets
        e=Engine([],Config());records=[]
        async def handler(ws):
            x=json.loads(await ws.recv());self.assertEqual(x['assets_ids'],['b0','b1']);await ws.wait_closed()
        def handle(r): records.append(r);run_record(e,r)
        async with websockets.serve(handler,'127.0.0.1',0) as server:
            with patch('esports_quant.feed.WS',f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}'):
                await stream([],1.,handle,refresh=lambda:pair('b'),plan=lambda m,t:e.catalog_plan(m,2,t),interval=.05)
        self.assertEqual(e.subscribed,{'b0','b1'})

class DashboardDynamic(unittest.TestCase):
    def test_empty_start_new_market_and_report(self):
        async def fake(ms,secs,handle,**kw):
            self.assertEqual(ms,[])
            handle(kw['plan'](pair('b'),1))
            handle({'type':'book','asset':'b0','t':2,'bids':[[.49,100]],'asks':[[.51,100]]})
        with tempfile.TemporaryDirectory() as d,patch('esports_quant.webui.discover',return_value=[]),patch('esports_quant.webui.stream',fake):
            app=Dashboard(d);app.start({'mode':'live','seconds':10,'games':['CS2']});app.thread.join(5);s=app.snapshot()
            self.assertEqual(s['status'],'finished',s['message']);self.assertEqual(s['book_updates'],1);self.assertEqual(s['report']['catalog']['observed_events'],1)
