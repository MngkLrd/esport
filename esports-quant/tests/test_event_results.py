import json,tempfile,time,unittest
from pathlib import Path
from esports_quant.webui import Dashboard

class EventResultsTest(unittest.TestCase):
    def test_confirmed_results_even_without_trades(self):
        with tempfile.TemporaryDirectory() as root:
            app=Dashboard(root)
            app.start({'mode':'demo','seconds':1,'games':['CS2','LoL'],'tracking':'compact'})
            app.thread.join(10)
            s=app.snapshot()
            self.assertEqual(s['status'],'finished',s['message'])
            self.assertEqual(s['event_results_total'],2)
            self.assertEqual(len(s['event_results']),2)
            self.assertEqual({r['game'] for r in s['event_results']},{'CS2','LoL'})
            self.assertTrue(all(r['clock']=='elapsed' and r['outcome'] for r in s['event_results']))
            saved=json.loads((Path(root)/s['run_id']/'report.json').read_text())
            self.assertEqual(saved['event_results'],s['event_results'])
            events=[json.loads(line) for line in (Path(root)/s['run_id']/'events.jsonl').read_text().splitlines()]
            self.assertEqual([r for r in events if r['type']=='event_result'],s['event_results'])
