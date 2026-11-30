import tempfile,sys,unittest
from unittest.mock import patch
from esports_quant import __main__ as cli

class CliDefaults(unittest.TestCase):
    def test_live_cli_defaults_to_twenty_minutes(self):
        seen={}
        async def fake_stream(markets,seconds,handle,**kwargs):
            seen['seconds']=seconds
        with tempfile.TemporaryDirectory() as root:
            with patch.object(sys,'argv',['esports_quant','--out',root,'live']), \
                 patch('esports_quant.__main__.discover',return_value=[]), \
                 patch('esports_quant.__main__.stream',fake_stream), \
                 patch('builtins.print'):
                cli.main()
        self.assertEqual(seen['seconds'],1200)

if __name__=='__main__':
    unittest.main()
