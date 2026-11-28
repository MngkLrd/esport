import csv,json,tempfile,time,unittest,asyncio
from pathlib import Path
from unittest.mock import patch
from esports_quant.tracking import Tracker,BoundedLog
from esports_quant.webui import Dashboard
from esports_quant.core import Market

class TrackingTests(unittest.TestCase):
    def test_limit_no_partial_record(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'data'; log=BoundedLog(p,32)
            for _ in range(10): log.write({'x':'abc'})
            log.close(); self.assertLessEqual(p.stat().st_size,32); self.assertTrue(log.capped); self.assertGreater(log.omitted,0)
            self.assertTrue(all(json.loads(line)=={'x':'abc'} for line in p.read_text().splitlines()))
    def test_full_tape_cap(self):
        with tempfile.TemporaryDirectory() as d:
            t=Tracker(d,'full',{'source':'demo','config':{}},event_limit=20,tape_limit=100)
            for _ in range(20): t.record({'type':'book','data':'x'*50}); t.event({'type':'test'})
            self.assertFalse(t.status()['tape_complete']); self.assertGreater(t.status()['tape_omitted'],0); self.assertGreater(t.status()['events_omitted'],0); t.close()
    def test_48h_compact_checkpoint_and_archive(self):
        m=Market('a','e','m','CS2','map','Demo','A')
        async def mock_stream(ms,secs,handle,**kwargs):
            self.assertEqual(secs,172800)
            for t in range(0,secs+1,60):
                handle({'type':'book','asset':'a','t':float(t+1),'source':float(t+1),'bids':[[.49,100]],'asks':[[.51,100]]})
            handle({'type':'tick','t':float(secs+2)})
        with tempfile.TemporaryDirectory() as d,patch('esports_quant.webui.discover',return_value=[m]),patch('esports_quant.webui.stream',mock_stream):
            app=Dashboard(d); app.start({'mode':'live','seconds':172800,'tracking':'compact','portfolio_mode':'shared'})
            app.thread.join(20); s=app.snapshot(); self.assertEqual(s['status'],'finished',s['message'])
            path=Path(d)/s['run_id']; self.assertFalse((path/'tape.jsonl').exists()); self.assertLessEqual(len(s['history']),1200)
            report=json.loads((path/'report.json').read_text()); self.assertEqual(report['status'],'finished'); self.assertEqual(report['book_updates'],2881)
            with (path/'timeline.csv').open() as f: rows=list(csv.DictReader(f))
            self.assertGreaterEqual(len(rows),2880); self.assertLess((path/'timeline.csv').stat().st_size,1024**2)
            self.assertEqual(float(rows[-1]['equity_market']),100)
            self.assertEqual(Dashboard(d).archive()[0]['status'],'finished'); self.assertIn('timeline.csv',Dashboard(d).archive()[0]['files'])
    def test_interrupted_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'live-abcd';path.mkdir();t=Tracker(path,'compact',{'source':'live','config':{}})
            t.checkpoint({'last_time':1,'strategies':[{'strategy':'shared','cash':100}]},1,{},'running');t.close()
            self.assertEqual(Dashboard(d).archive()[0]['status'],'interrupted')
    def test_archive_http_download(self):
        import threading,urllib.request,urllib.error
        from http.server import ThreadingHTTPServer
        from esports_quant.webui import Handler
        with tempfile.TemporaryDirectory() as d:
            app=Dashboard(d);app.start({'mode':'demo','seconds':10,'tracking':'compact','games':['CS2']});app.thread.join(10)
            rid=app.snapshot()['run_id']
            with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
                server.app=app;th=threading.Thread(target=server.serve_forever,daemon=True);th.start()
                try:
                    url=f'http://127.0.0.1:{server.server_port}/api/archive'
                    self.assertEqual(json.load(urllib.request.urlopen(url))[0]['id'],rid)
                    with urllib.request.urlopen(url+'/'+rid+'/timeline.csv') as r:
                        self.assertIn('attachment',r.headers['Content-Disposition']);self.assertIn(b'equity_market',r.read())
                    with self.assertRaises(urllib.error.HTTPError) as cm:urllib.request.urlopen(url+'/'+rid+'/../config.json')
                    self.assertEqual(cm.exception.code,404)
                finally:server.shutdown();th.join()
