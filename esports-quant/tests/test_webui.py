import json, tempfile, time, unittest, threading, urllib.request, urllib.error
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from esports_quant.webui import Dashboard, Handler
from esports_quant.core import Config, Engine, Market, Book

class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.app=Dashboard(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def wait(self):
        for _ in range(500):
            s=self.app.snapshot()
            if s['status'] in ('finished','error','stopped'): return s
            time.sleep(.01)
        self.fail('session timeout')
    def test_demo_and_filters(self):
        self.app.start(dict(mode='demo',games=['CS2'],seconds=900,config={'bank':200,'stake':7})); s=self.wait()
        self.assertEqual(s['status'],'finished'); self.assertEqual(len(s['markets']),2)
        self.assertEqual(s['config']['bank'],200); self.assertEqual(s['book_updates'],1800)
        self.assertTrue(s['history']); self.assertEqual(len(s['report']['strategies']),3)
        self.assertTrue((Path(self.tmp.name)/s['run_id']/'report.json').exists())
    def test_validation(self):
        for c in ({'bank':float('nan')},{'stake':101},{'delay':11},{'bank':True}):
            with self.assertRaises(ValueError): self.app.start(dict(mode='demo',config=c))
    def test_live_stop_and_duplicate(self):
        import asyncio
        m=Market('a','e','m','CS2','map','Demo','A')
        async def mock_stream(ms,secs,handle,**kwargs):
            while True:
                handle({'type':'book','asset':'a','t':time.time(),'bids':[[.49,100]],'asks':[[.51,100]]}); await asyncio.sleep(.02)
        with patch('esports_quant.webui.discover',return_value=[m]),patch('esports_quant.webui.stream',mock_stream):
            self.app.start({'mode':'live','seconds':10})
            with self.assertRaises(ValueError): self.app.start({'mode':'demo'})
            time.sleep(.1); self.app.stop(); s=self.wait()
            self.assertEqual(s['status'],'stopped'); self.assertGreater(s['book_updates'],0)
    def test_live_no_data_error(self):
        async def empty(*args,**kwargs): pass
        m=Market('a','e','m','CS2','map','Demo','A')
        with patch('esports_quant.webui.discover',return_value=[m]),patch('esports_quant.webui.stream',empty):
            self.app.start({'mode':'live','seconds':1}); self.assertEqual(self.wait()['status'],'error')
    def test_http_security_and_validation(self):
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
            server.app=self.app; th=threading.Thread(target=server.serve_forever,daemon=True); th.start()
            try:
                url=f'http://127.0.0.1:{server.server_port}'
                self.assertEqual(urllib.request.urlopen(url).status,200)
                self.assertEqual(json.load(urllib.request.urlopen(url+'/api/config'))['bank'],100)
                for headers,code in [({'Origin':'https://example.com','Content-Type':'application/json'},403),({'Content-Type':'application/json'},400)]:
                    req=urllib.request.Request(url+'/api/start',data=b'{"mode":"invalid"}',headers=headers)
                    with self.assertRaises(urllib.error.HTTPError) as cm: urllib.request.urlopen(req)
                    self.assertEqual(cm.exception.code,code)
            finally: server.shutdown(); th.join()

class DepthTest(unittest.TestCase):
    def test_repeated_depth_cannot_be_reused(self):
        c=Config(depth_haircut=1,delay=0,slippage=0); m=Market('a','e','m','CS2','map','A','A'); e=Engine([m],c); p=e.portfolios[0]
        b=lambda t,d:Book({.49:d},{.5:100},t,t,True)
        p.enter('a',b(1,100),1,'test'); e.update('a',b(1,100),1); p.exit('a',2,'test'); e.update('a',b(2,2),2)
        qty=p.pos['a'].qty; e.update('a',b(5,2),5); self.assertAlmostEqual(qty,p.pos['a'].qty)
        e.update('a',b(8,100),8); self.assertNotIn('a',p.pos)
