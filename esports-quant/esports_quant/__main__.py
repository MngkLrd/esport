import argparse, asyncio, json, random, time, logging, pathlib
from dataclasses import asdict
from .core import Market, Config, Engine, Book
from .feed import discover,stream,reconcile_resolutions,GAMES,ESPORTS
from .tracking import Tracker, MODES
from .learning import OnlineLearner

def write(f,x): f.write(json.dumps(x,ensure_ascii=False,allow_nan=False)+'\n')
def run_record(e,r):
    t=r['t']; kind=r['type']
    if kind=='book': e.update(r['asset'],Book(dict(r['bids']),dict(r['asks']),t,r.get('source'),True),t)
    elif kind=='gap': e.invalidate(t)
    elif kind=='resolution': e.resolve(r['market'],r['winner'],t)
    elif kind=='tick': e.tick(t)
    elif kind=='policy': e.set_policy(r['policy'])
    elif kind=='catalog': e.apply_catalog(r)
    elif kind=='scan_error': e.scan_error(r)

def demo(seed,seconds=900,games=('CS2','LoL','Dota 2')):
    rng=random.Random(seed); markets=[Market(f'{g}-{i}',g,g,g,'map' if g in ESPORTS else 'match',g,f'Team {i}') for g in games for i in range(2)]
    def records():
        for t in range(1,seconds+1):
            for j,g in enumerate(games):
                import math
                p=.5+.24*math.sin(t/(20+j*4))+.03*rng.gauss(0,1)
                for i,v in enumerate((p,1-p)):
                    v=max(.07,min(.93,v)); b=round(v-.01,3); a=round(v+.01,3); depth=rng.randint(30,250)
                    if 410<t<420: depth=1
                    yield {'type':'book','asset':f'{g}-{i}','t':float(t),'source':float(t),'bids':[(b,depth),(round(b-.005,3),depth)],'asks':[(a,depth),(round(a+.005,3),depth)]}
        for g in games: yield {'type':'resolution','t':float(seconds+1),'market':g,'winner':f'{g}-0'}
    return markets,records()

def main():
    ap=argparse.ArgumentParser(description='Esports Quant PAPER research terminal')
    ap.add_argument('--tracking',choices=MODES,default=None,help='Compact recording by default for live; full for demo/replay, capped at 256 MiB'); ap.add_argument('--config',default=None); ap.add_argument('--out',default='runs'); sub=ap.add_subparsers(dest='mode',required=True)
    d=sub.add_parser('discover'); d.add_argument('--include-scheduled',action='store_true'); d.add_argument('--limit',type=int,default=60)
    d=sub.add_parser('live'); d.add_argument('--seconds',type=int,default=1200); d.add_argument('--limit',type=int,default=60); d.add_argument('--markets',help='JSON market list from discover or manually checked metadata'); d.add_argument('--include-scheduled',action='store_true'); d.add_argument('--refresh',type=int,default=60,help='Seconds between live scans; 0 disables')
    d=sub.add_parser('demo'); d.add_argument('--seed',type=int,default=42)
    d=sub.add_parser('replay'); d.add_argument('tape')
    args=ap.parse_args(); logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    config_path=pathlib.Path(args.config or 'config.json')
    cfg=Config(**json.loads(config_path.read_text(encoding='utf-8'))) if config_path.exists() else Config()
    if args.config and not config_path.exists(): ap.error('Config file not found')
    if args.mode=='discover':
        try: ms=discover(args.include_scheduled,limit=args.limit)
        except RuntimeError as exc: ap.exit(1,f'{exc}\n')
        print(json.dumps([asdict(m) for m in ms],ensure_ascii=False,indent=2)); return
    initial_error=None
    if args.mode=='demo': ms,records=demo(args.seed)
    elif args.mode=='live':
        if args.seconds<=0: ap.error('seconds must be positive')
        if args.refresh<0 or (args.refresh and args.refresh<15): ap.error('refresh must be 0 or >=15 seconds')
        try: ms=[Market(**m) for m in json.loads(pathlib.Path(args.markets).read_text(encoding='utf-8'))] if args.markets else discover(args.include_scheduled,limit=args.limit)
        except RuntimeError as exc:
            if args.markets or not args.refresh: raise
            initial_error=str(exc); ms=[]
        if not ms and (args.markets or not args.refresh): ap.error('No eligible live markets.')
    else:
        source_report=pathlib.Path(args.tape).with_name('report.json')
        if source_report.exists():
            info=json.loads(source_report.read_text(encoding='utf-8')).get('tracking',{})
            if info.get('mode')=='full' and not info.get('tape_complete',True): ap.error('Tape exceeded its recording limit; complete replay unavailable.')
        f=open(args.tape,encoding='utf-8'); meta=json.loads(next(f)); cfg=Config.from_record(meta['config']) if args.config is None and 'config' in meta else cfg; ms=[Market(**m) for m in meta['markets']]; records=(json.loads(line) for line in f)
    path=pathlib.Path(args.out)/f'{args.mode}-{time.time_ns()}'; path.mkdir(parents=True)
    print(f'PAPER ONLY | {len(ms)} outcome tokens | {path}',flush=True)
    opts={'portfolio_mode':meta.get('portfolio_mode','compare'),'policy':meta.get('policy')} if args.mode=='replay' else {}
    tracking=args.tracking or ('compact' if args.mode=='live' else 'full')
    learner=OnlineLearner(pathlib.Path(args.out)/'learning_model_v3.json',enabled=(args.mode=='live'))
    if args.mode=='live':
        known_assets={m.asset for m in ms}
        for market_meta in learner.restored_markets():
            if market_meta['asset'] not in known_assets:
                ms.append(Market(**market_meta)); known_assets.add(market_meta['asset'])
    e=Engine(ms,cfg,learner=learner,**opts); tracker=Tracker(path,tracking,{'type':'meta','markets':[asdict(m) for m in ms],'config':asdict(cfg),'source':args.mode,'portfolio_mode':e.portfolio_mode,'policy':e.policy,'learning':learner.report()})
    e.emit=tracker.event
    for p in e.portfolios: p.emit=tracker.event
    started=time.monotonic(); counts={'book_updates':0,'feed_gaps':0}; status='finished'
    def handle(r):
        tracker.record(r); run_record(e,r)
        if r['type']=='book': counts['book_updates']+=1
        elif r['type']=='gap': counts['feed_gaps']+=1
        now=time.monotonic()
        if tracker.due(e.t,now): tracker.checkpoint(e.report(),now-started,counts,'running')
    try:
        if initial_error: handle({'type':'scan_error','t':time.time(),'error':initial_error})
        if args.mode=='live':
            options={'reconcile':lambda snapshot:reconcile_resolutions(snapshot),'reconcile_interval':30}
            if not args.markets and args.refresh:
                options.update(refresh=lambda:discover(args.include_scheduled,limit=args.limit),
                               plan=lambda found,t:e.catalog_plan(found,args.limit,t),interval=args.refresh)
            asyncio.run(stream(ms,args.seconds,handle,**options))
        else:
            for r in records: handle(r)
    except KeyboardInterrupt:
        status='stopped'; print('Interrupted; open positions remain in report.')
    except Exception:
        status='error'; raise
    finally:
        result=e.report(); tracker.checkpoint(result,time.monotonic()-started,counts,status,force=True); tracker.close()
        print(json.dumps({**result,**counts,'source':args.mode,'config':asdict(cfg),'tracking':tracker.status()},ensure_ascii=False,indent=2))
        if args.mode=='replay': f.close()
if __name__=='__main__': main()
