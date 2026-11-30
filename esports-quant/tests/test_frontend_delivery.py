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
    finally:server.shutdown();thread.join()
