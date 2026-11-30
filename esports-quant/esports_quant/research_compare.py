"""Compare FDM hypotheses on an identical recorded tape, without tuning.
All results are counterfactual, with independent virtual banks. Policy events
are deliberately ignored: every profile evaluates the same recorded universe.
"""
import argparse,json
from dataclasses import replace
from .core import Market,Config,Engine
from .__main__ import run_record

def compare(path):
    with open(path,encoding='utf-8') as f:
        meta=json.loads(next(f)); ms=[Market(**m) for m in meta['markets']]
        cfg=Config.from_record(meta['config']) if 'config' in meta else Config(); profiles=('legacy','low','balanced','high')
        engines=[Engine(ms,replace(cfg,fdm_model=p),portfolio_mode='shared',policy={'strategy':'fdm'}) for p in profiles]
        n=0
        for line in f:
            r=json.loads(line); n+=1
            if r['type']=='policy': continue
            for e in engines: run_record(e,r)
    results=[]
    for profile,e in zip(profiles,engines):
        r=e.report(); p=r['strategies'][0]
        results.append({'profile':profile,'signal_evaluations':r['recovery_stats'],**{k:p[k] for k in ('entries','closed','wins','realized_pnl','equity_market','equity_conservative','max_drawdown','accounting_error','open_positions','entry_filters')}})
    return {'mode':'PAPER_ONLY','records':n,'initial_bank_each':cfg.bank,'profiles':results,'note':'One tape is not an independent profitability validation; signal evaluations are correlated ticks, not trades.'}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('tape');a=p.parse_args();print(json.dumps(compare(a.tape),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
