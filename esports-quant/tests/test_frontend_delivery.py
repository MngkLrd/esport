import json,tempfile,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from unittest.mock import patch
from http.server import ThreadingHTTPServer
from esports_quant.webui import Handler,Dashboard
class FrontendDelivery(unittest.TestCase):
 def test_export_and_embedded_routes(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)/'out';root.mkdir();(root/'index.html').write_text('<html>Native test</html>'); (root/'_next').mkdir();(root/'_next'/'test.js').write_text('test')
   with patch('esports_quant.webui.FRONTEND',root),ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
    server.app=Dashboard(Path(d)/'runs');thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();url=f'http://127.0.0.1:{server.server_port}'
    try:
     self.assertIn(b'Native test',urllib.request.urlopen(url).read())
     self.assertEqual(urllib.request.urlopen(url+'/_next/test.js').read(),b'test')
     with urllib.request.urlopen(url+'/legacy?embedded=1&page=settings') as r:self.assertIn("frame-ancestors 'self'",r.headers['Content-Security-Policy'])
     with self.assertRaises(urllib.error.HTTPError) as cm:urllib.request.urlopen(url+'/_next/%2e%2e/%2e%2e/secret')
     self.assertEqual(cm.exception.code,404)
     self.assertEqual(urllib.request.urlopen(url+'/api/state').status,200)
     config=json.loads(urllib.request.urlopen(url+'/api/config').read())
     self.assertEqual(config['fdm_attempts'],3)
     self.assertEqual(config['fdm_finish'],'first')
     self.assertAlmostEqual(config['fdm_attempt_decay'],.8)
     legacy=urllib.request.urlopen(url+'/legacy').read().decode('utf-8')
     self.assertIn('Максимум попыток (1–3)',legacy)
     self.assertIn('Следующая попытка, % от предыдущей',legacy)
     self.assertIn('legacyFdmDefaults',legacy)
     self.assertIn('x.seconds===300?1200:x.seconds',legacy)
     self.assertIn('duration_version:3',legacy)
    finally:server.shutdown();thread.join()

 def test_api_default_duration_is_twenty_minutes(self):
  with tempfile.TemporaryDirectory() as d,patch('esports_quant.webui.threading.Thread') as thread:
   app=Dashboard(Path(d)/'runs')
   state=app.start({'mode':'demo','policy':{'strategy':'all'}})
   self.assertEqual(state['seconds'],1200)
   self.assertEqual(thread.call_args.kwargs['args'][3],1200)

 def test_feed_health_is_exposed_and_saved_in_report(self):
  import time
  from esports_quant.core import Market
  markets=[Market('a','event','condition','CS2','map','Map winner','A'),
           Market('b','event','condition','CS2','map','Map winner','B')]
  async def fake_stream(ms,secs,handle,**kwargs):
   handle({'type':'feed_status','t':time.time(),'status':'connected','connected':True,
           'reconnects':0,'last_book_at':time.time(),'reconciled_resolutions':0})
   handle({'type':'book','asset':'a','t':time.time(),'bids':[[.49,100]],'asks':[[.51,100]]})
   handle({'type':'feed_status','t':time.time(),'status':'session_finished','connected':False,
           'reconnects':1,'last_book_at':time.time(),'reconciled_resolutions':1})
  with tempfile.TemporaryDirectory() as d,patch('esports_quant.webui.discover',return_value=markets),patch('esports_quant.webui.stream',fake_stream):
   app=Dashboard(Path(d)/'runs')
   app.start({'mode':'live','seconds':10,'games':['CS2']})
   app.thread.join(5)
   state=app.snapshot()
  self.assertEqual(state['feed_health']['status'],'session_finished')
  self.assertEqual(state['feed_health']['reconnects'],1)
  self.assertEqual(state['feed_health']['reconciled_resolutions'],1)
  self.assertEqual(state['report']['feed_health']['status'],'session_finished')
