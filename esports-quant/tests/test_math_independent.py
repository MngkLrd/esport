"""Independent combinatorial and decimal oracles; no network or private orders."""
import unittest, math, random
from decimal import Decimal as D, ROUND_HALF_UP
from esports_quant.core import Book, Config, Engine, Market, walk
from esports_quant.feed import Decoder
from esports_quant.mathmodels import mr12

class IndependentMath(unittest.TestCase):
    def test_decimal_multilevel_buy_and_sell(self):
        c=Config(depth_haircut=1,slippage=.002)
        book=Book({.34:50,.33:100,.32:150},{.35:100},1,1,True)
        asks=Book({.29:100},{.30:50,.31:100,.32:150},1,1,True)
        def oracle(rows,side):
            value=cost=D(0)
            for p,n in rows:
                p,n=D(str(p)),D(n)
                raw=n*D('.05')*p*(1-p)
                commission=raw.quantize(D('.00001'),rounding=ROUND_HALF_UP)
                if commission<D('.00001'): commission=D(0)
                slip=n*D('.002')
                value+=n*p; cost+=commission+slip
            return float(value+cost if side=='buy' else value-cost),float(cost)
        for b,side,rows,kwargs in [(asks,'buy',[(.30,50),(.31,100),(.32,150)],{'budget':100}), (book,'sell',[(.34,50),(.33,100),(.32,150)],{'qty':300})]:
            qty,cash,expenses=walk(b,side,.05,c,**kwargs)
            expected,fee=oracle(rows,side)
            self.assertAlmostEqual(qty,300); self.assertAlmostEqual(cash,expected,places=10); self.assertAlmostEqual(expenses,fee,places=10)
    def test_partial_exit_then_settlement_decimal(self):
        c=Config(depth_haircut=1,slippage=.002,delay=0)
        m=Market('a','e','m','CS2','map','Demo','A'); e=Engine([m],c); p=e.portfolios[0]
        b=Book({.49:100},{.50:100},1,1,True); p.enter('a',b,1,'test'); e.update('a',b,1)
        cost=D(str(p.pos['a'].cost)); q=D(str(p.pos['a'].qty)); cash_before=D(str(p.cash))
        p.exit('a',2,'test'); e.update('a',Book({.55:2},{.56:100},2,2,True),2)
        commission=(D(2)*D('.05')*D('.55')*D('.45')).quantize(D('.00001'),rounding=ROUND_HALF_UP)
        if commission<D('.00001'): commission=D(0)
        proceeds=D(2)*D('.55')-commission-D(2)*D('.002')
        self.assertAlmostEqual(p.pos['a'].cost,float(cost*(q-2)/q),places=10)
        e.resolve('m','a',3)
        self.assertAlmostEqual(p.cash,float(cash_before+proceeds+q-2),places=5)
        self.assertAlmostEqual(p.realized,p.cash-100,places=5)
    def test_mr12_independent_oracle_grid(self):
        for q in (0,.01,.1,.25,.4,.45,.5,.55,.6,.75,.9,.99,1):
            r=1-q
            # Independent closed-form negative binomial regulation, conditional overtime.
            ot=sum(math.comb(3+k,k)*q**4*r**k for k in range(3))
            tie=math.comb(6,3)*q**3*r**3
            ot/=1-tie
            for a in range(13):
                for b in range(13):
                    n=13-a
                    win=sum(math.comb(n-1+k,k)*q**n*r**k for k in range(12-b))
                    tied=math.comb(24-a-b,12-a)*q**(12-a)*r**(12-b)
                    self.assertAlmostEqual(mr12(a,b,q),win+tied*ot,places=12)
    def test_fee_precision_and_minimum(self):
        from esports_quant.core import fee
        self.assertAlmostEqual(fee(1,.5,.05),.0125)
        self.assertEqual(fee(.001,.5,.05),.00001)
        self.assertEqual(fee(.0001,.5,.05),0.)

    def test_invalid_mr12(self):
        for a,b,q in [(1.2,2,.5),(True,1,.5),(0,0,float('nan')),(13,13,.5)]:
            with self.assertRaises(ValueError): mr12(a,b,q)
    def test_invalid_market_metadata(self):
        for kwargs in ({'fee_rate':-1},{'fee_rate':float('nan')},{'min_size':float('inf')}):
            with self.assertRaises(ValueError): Market('a','e','m','CS2','map','A','A',**kwargs)

class Regression(unittest.TestCase):
    def snapshot(self,timestamp=1):
        return {'event_type':'book','asset_id':'a','timestamp':timestamp,'bids':[{'price':'.49','size':'100'}],'asks':[{'price':'.5','size':'100'}]}
    def test_no_freshness_reset(self):
        d=Decoder(); self.assertEqual(len(list(d.decode(self.snapshot(),1))),1)
        self.assertFalse(list(d.decode(self.snapshot(None),10)))
        self.assertEqual(d.books['a'].t,1)
        changed=self.snapshot(None); changed['asks'][0]['size']='101'
        self.assertEqual(list(d.decode(changed,11))[0]['source'],1)
        self.assertFalse(d.books['a'].fresh(11,5))
    def test_gap_preserves_mark_without_fake_halt(self):
        c=Config(delay=0,depth_haircut=1,loss_limit=.04); m=Market('a','e','m','CS2','map','A','A'); e=Engine([m],c); p=e.portfolios[0]
        b=Book({.49:100},{.50:100},1,1,True); p.enter('a',b,1,'test'); e.update('a',b,1)
        before=p.mark; dd=p.dd; e.invalidate(2); self.assertAlmostEqual(p.mark,before); self.assertEqual(p.dd,dd); self.assertFalse(p.halted); self.assertTrue(p.data_guard); self.assertNotIn('a',p.pending); self.assertAlmostEqual(p.equity({},2),95,places=5); self.assertEqual(p.market_equity({},2)[1],1)
        e.invalidate(1); self.assertEqual(e.t,2)
    def test_old_resolution_ignored(self):
        m=Market('a','e','m','CS2','map','A','A'); e=Engine([m],Config()); e.tick(10)
        e.resolve('m','a',9); e.resolve('m','a',float('nan')); self.assertFalse(e.resolved)
        e.resolve('m','a',10); self.assertIn('a',e.resolved)

    def test_bad_snapshot_not_a_valid_book(self):
        for change in ({'bids':[{'price':'.49','size':'nan'}]}, {'bids':[{'price':'.49','size':'100'},{'price':'.49','size':'20'}]}, {'asks':None}):
            d=Decoder(); raw=self.snapshot(); raw.update(change)
            with self.assertRaises(ValueError): list(d.decode(raw,1))
            self.assertFalse(d.books)
