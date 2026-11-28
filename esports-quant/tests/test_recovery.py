import unittest
from esports_quant.recovery import features,evaluate
from esports_quant.core import Engine,Market,Config,Book

class RecoveryTest(unittest.TestCase):
    def feat(self, obs=None, other=.43):
        return features(obs or [(0,.69),(2,.62),(4,.52),(6,.57)],.565,.575,100,80,other,.05,.002,.04,3)
    def test_ordered_drop(self):
        f=self.feat([(0,.40),(2,.70),(4,.60),(6,.65)])
        self.assertAlmostEqual(f['drop'],.10);self.assertAlmostEqual(f['bounce'],.05)
    def test_no_drop(self):
        self.assertIsNone(self.feat([(0,.4),(1,.5),(2,.6)]))
    def test_pair_required(self):
        for p in ('low','balanced','high'):
            self.assertFalse(evaluate(self.feat(other=None),p)['eligible'])
    def test_nested_profiles(self):
        for q in range(1,99):
            f=self.feat(other=q/100)
            result=[evaluate(f,p)['eligible'] for p in ('low','balanced','high')]
            self.assertEqual(result,sorted(result))
    def test_inactive_sizing(self):
        Config(bank=100,stake=200,sizing_mode='score',stake_min=2,stake_max=10)
        Config(bank=100,stake=-1,sizing_mode='percent',stake_percent=5,stake_min=200,stake_max=1)
    def test_unique_reference(self):
        e=Engine([Market('a','e','m','CS2','map','M','A'),Market('b','e','m','CS2','map','M','B')],Config())
        e.update('a',Book({.60:100},{.62:100},1,1,True),1)
        e.update('b',Book({.50:100},{.52:100},1,1,True),1)
        self.assertEqual(e.reference_favorite['m'],'a')
    def test_scenario_scores(self):
        d=evaluate(self.feat(),'balanced')
        for k in ('score','continuation','noise','execution'): self.assertTrue(0<=d[k]<=1)
    def test_engine_multifactor(self):
        e=Engine([Market('a','e','m','CS2','map','M','A'),Market('b','e','m','CS2','map','M','B')],Config(fdm_model='high',lookback=8,min_signal=.04,delay=0),portfolio_mode='shared',policy={'strategy':'fdm'})
        for t,v in [(1,.69),(3,.62),(5,.52),(7,.57)]:
            e.update('b',Book({1-v-.005:1000},{1-v+.005:1000},t,t,True),t)
            e.update('a',Book({v-.005:1000},{v+.005:1000},t,t,True),t)
        self.assertGreater(e.recovery_stats['evaluations'],0)
        self.assertGreater(e.recovery_stats['eligible'],0)
        self.assertTrue(e.portfolios[0].pending or e.portfolios[0].pos)
    def test_compare_identical_tape(self):
        import tempfile,json
        from pathlib import Path
        from dataclasses import asdict
        from esports_quant.__main__ import demo,write
        from esports_quant.research_compare import compare
        ms,records=demo(42,12,('CS2',))
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'tape.jsonl'
            with path.open('w') as f:
                write(f,{'type':'meta','markets':[asdict(m) for m in ms],'config':asdict(Config())})
                for r in records: write(f,r)
            result=compare(path)
            self.assertEqual(result['records'],25)
            self.assertEqual([x['profile'] for x in result['profiles']],['legacy','low','balanced','high'])
            self.assertTrue(all(abs(x['accounting_error'])<1e-8 for x in result['profiles']))
