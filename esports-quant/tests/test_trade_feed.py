import tempfile, time, unittest
from esports_quant.webui import Dashboard, trade_row
from esports_quant.core import Market

class TradeFeedTest(unittest.TestCase):
    def test_fill_types_and_clock(self):
        m=Market('a','e','m','CS2','map','Example','A')
        for kind,key,amount in [('entry_fill','cost',10.12),('exit_fill','proceeds',11.34),('settlement','payout',0)]:
            r=trade_row({'type':kind,'t':1795873894.1082,'asset':'a','strategy':'shared',key:amount},m,'live')
            self.assertEqual((r['amount'],r['title'],r['clock'],r['t']),(amount,'Example','unix',1795873894.1082))
        self.assertIsNone(trade_row({'type':'entry_request'},m,'live'))
        self.assertEqual(trade_row({'type':'entry_fill','t':23.4,'cost':5},None,'demo')['clock'],'elapsed')
    def test_session_feed_matches_fills(self):
        import json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as root:
            app=Dashboard(root); app.start({'mode':'demo','seconds':900,'games':['CS2'],'tracking':'compact'})
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                s=app.snapshot()
                if s['status'] in ('finished','error','stopped'): break
                time.sleep(.02)
            self.assertEqual(s['status'],'finished')
            rows=[json.loads(line) for line in (Path(root)/s['run_id']/'events.jsonl').read_text().splitlines()]
            fills=[r for r in rows if r.get('type') in ('entry_fill','exit_fill','settlement')]
            self.assertTrue(fills)
            self.assertEqual([(r['type'],r['t']) for r in fills[-100:]],[(r['type'],r['t']) for r in s['trades']])
            self.assertTrue(all(r['clock']=='elapsed' and r['game']=='CS2' for r in s['trades']))
