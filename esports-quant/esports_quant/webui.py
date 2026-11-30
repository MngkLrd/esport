"""Loopback-only paper research dashboard; no credentials or trading endpoints."""
import argparse, asyncio, json, os, threading, time, uuid, webbrowser, re, shutil, math
from dataclasses import asdict
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote
import mimetypes
from .core import Config, Engine, Market, validate_policy
from .feed import discover, stream, reconcile_resolutions, GAMES
from .__main__ import demo, run_record
from .tracking import Tracker, MODES, atomic_report
from .learning import OnlineLearner

def trade_row(event, market, mode):
    """Only executed paper fills and settlements, never order requests."""
    kind=event.get('type')
    amount_key={'entry_fill':'cost','exit_fill':'proceeds','settlement':'payout'}.get(kind)
    if amount_key is None: return None
    return {'type':kind,'t':event['t'],'clock':'elapsed' if mode=='demo' else 'unix',
            'amount':event[amount_key],'asset':event.get('asset'),'strategy':event.get('strategy'),
            'game':market.game if market else '', 'title':market.title if market else event.get('asset',''),
            'outcome':market.outcome if market else '', 'qty':event.get('qty'), 'pnl':event.get('pnl')}

class Dashboard:
    def __init__(self, root):
        self.root=Path(root); self.root.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock(); self.stop_flag=threading.Event(); self.requested_policy=None; self.thread=None
        self.state={'status':'idle','report':None,'events':[],'trades':[],'event_results':[],'event_results_total':0,'history':[],'markets':[],'message':'','run_id':None,'feed_gaps':0,'book_updates':0,'feed_health':{'status':'idle','connected':False,'reconnects':0,'reconciled_resolutions':0}}
    def snapshot(self):
        with self.lock: return json.loads(json.dumps(self.state,allow_nan=False))
    @staticmethod
    def filters(data):
        games=data.get('games',['CS2','LoL','Dota 2']); kinds=data.get('kinds',['map','match']); limit=data.get('limit',120)
        if not isinstance(games,list) or not games or any(g not in GAMES for g in games): raise ValueError('Выберите дисциплины')
        if not isinstance(kinds,list) or not kinds or any(k not in ('map','match') for k in kinds): raise ValueError('Выберите типы рынков')
        if type(limit) is not int or not 2<=limit<=400 or limit%2: raise ValueError('Лимит исходов: чётное число от 2 до 400')
        return list(dict.fromkeys(games)),list(dict.fromkeys(kinds)),limit
    def scan(self,data):
        games,kinds,limit=self.filters(data)
        mode=data.get('mode','live')
        if mode=='demo': ms,_=demo(42,1,games)
        elif mode=='live': ms=discover(False,limit=limit,games=games,kinds=kinds)
        else: raise ValueError('Unknown mode')
        return {'markets':[asdict(m) for m in ms if m.kind in kinds]}
    def control(self,data):
        with self.lock:
            if self.state['status']!='running': raise ValueError('Нет активной сессии')
            previous=self.state.get('requested_policy') or self.state.get('policy') or {}
            known={m['event'] for m in self.state['markets']} | set(previous.get('events') or []) | set(previous.get('overrides',{}))
            policy=validate_policy(data,known)
            if self.state.get('portfolio_mode')=='compare' and 'fdm' in [policy['strategy'],*policy['overrides'].values()] and not self.state.get('fdm_enabled'):
                raise ValueError('FDM в сравнительном режиме нужно выбрать до запуска сессии')
            self.requested_policy=policy
            self.state['requested_policy']=policy
        return self.snapshot()
    def start(self,data):
        mode=data.get('mode'); games,kinds,limit=self.filters(data)
        portfolio_mode=data.get('portfolio_mode','compare')
        if portfolio_mode not in ('shared','compare'): raise ValueError('Invalid portfolio mode')
        policy=validate_policy(data.get('policy',{}))
        if policy['events']==[]: raise ValueError('Выберите хотя бы одно событие')
        if mode not in ('demo','live'): raise ValueError('Unknown mode')
        if mode=='live':
            import importlib.util
            if importlib.util.find_spec('websockets') is None: raise ValueError('Для Live установите: python -m pip install -r requirements.txt')
        cfg=Config(**data.get('config',{})); seconds=data.get('seconds',1200); seed=data.get('seed',42)
        tracking=data.get('tracking','full' if mode=='demo' else 'compact')
        if tracking not in MODES: raise ValueError('Invalid tracking mode')
        if type(seconds) is not int or not 1<=seconds<=(3600 if mode=='demo' else 172800) or type(seed) is not int or not 0<=seed<=2**32-1: raise ValueError('Invalid duration or seed')
        with self.lock:
            if self.state['status'] in ('starting','running','stopping'): raise ValueError('A session is already running')
            self.stop_flag=threading.Event(); self.requested_policy=None; rid=f'{mode}-{uuid.uuid4().hex[:12]}'
            self.state={'status':'starting','report':None,'events':[],'trades':[],'event_results':[],'event_results_total':0,'history':[],'markets':[],'message':'Подготовка сессии','run_id':rid,'mode':mode,'config':asdict(cfg),'feed_gaps':0,'book_updates':0,'elapsed':0,'seconds':seconds,'portfolio_mode':portfolio_mode,'policy':policy,'tracking_mode':tracking,'feed_health':{'status':'connecting','connected':False,'reconnects':0,'reconciled_resolutions':0}}
            self.thread=threading.Thread(target=self.worker,args=(rid,mode,cfg,seconds,seed,games,kinds,self.stop_flag,limit,portfolio_mode,policy,tracking),daemon=True); self.thread.start()
        return self.snapshot()
    def stop(self):
        with self.lock:
            if self.state['status'] in ('starting','running','stopping'):
                self.stop_flag.set(); self.state['status']='stopping'; self.state['message']='Остановка сбора данных; позиции не закрываются автоматически'
        return self.snapshot()
    def worker(self,rid,mode,cfg,seconds,seed,games,kinds,stop,limit,portfolio_mode,policy,tracking):
        path=self.root/rid; e=None; started=time.monotonic(); last=0; last_hist=-1e30; counts={'book_updates':0,'feed_gaps':0}; failed=None; tracker=None; initial_error=None; hist_step=max(5,math.ceil(seconds/1100))
        try:
            path.mkdir()
            if mode=='demo': ms,records=demo(seed,seconds,games)
            else:
                try: ms=discover(False,limit=limit,games=games,kinds=kinds)
                except RuntimeError as exc:
                    if policy['events'] is not None: raise
                    initial_error=str(exc); ms=[]
            ms=[m for m in ms if m.game in games and m.kind in kinds]
            if stop.is_set(): return
            learner=OnlineLearner(self.root/'learning_model_v3.json',enabled=(mode=='live'))
            if mode=='live':
                known_assets={m.asset for m in ms}
                for meta in learner.restored_markets():
                    if meta['asset'] not in known_assets:
                        ms.append(Market(**meta)); known_assets.add(meta['asset'])
            if not ms and (mode=='demo' or policy['events'] is not None): raise RuntimeError('Нет подходящих активных рынков. Измените фильтры или повторите позже.')
            known={m.event for m in ms}; missing=set(policy['events'] or [])-known
            policy=validate_policy({'strategy':policy['strategy'],'events':None if policy['events'] is None else list(set(policy['events'])&known),'overrides':{k:v for k,v in policy['overrides'].items() if k in known}},known)
            if policy['events']==[]: raise RuntimeError('Выбранные события больше не доступны. Обновите список.')
            tracker=Tracker(path,tracking,{'type':'meta','markets':[asdict(m) for m in ms],'config':asdict(cfg),'source':mode,'portfolio_mode':portfolio_mode,'policy':policy,'learning':learner.report()})
            def emit(x):
                tracker.event(x)
                row=trade_row(x,e.markets.get(x.get('asset')) if e is not None else None,mode)
                with self.lock:
                    self.state['events']=(self.state['events']+[x])[-100:]
                    if row is not None: self.state['trades']=(self.state['trades']+[row])[-100:]
            e=Engine(ms,cfg,emit,portfolio_mode=portfolio_mode,policy=policy,learner=learner)
            if initial_error:
                r={'type':'scan_error','t':time.time(),'error':initial_error}; tracker.record(r); run_record(e,r)
            with self.lock:
                self.state.update(status='stopping' if stop.is_set() else 'running',markets=[asdict(m) for m in ms],message=('Виртуальная торговля' if ms else 'Ожидание новых матчей')+(f'; недоступных выбранных событий: {len(missing)}' if missing else ''),entry_assets=list(e.entry_assets),policy=policy,requested_policy=None,fdm_enabled=any(p.name=='fdm' for p in e.portfolios))
            def publish(force=False):
                nonlocal last,last_hist
                now=time.monotonic()
                if force or now-last>=1 or tracker.due(e.t,now):
                    report=e.report(); last=now
                    with self.lock: report.update(event_results=self.state['event_results'].copy(),event_results_total=self.state['event_results_total'],feed_health=self.state.get('feed_health'))
                    with self.lock:
                        self.state.update(report=report,elapsed=now-started,tracking=tracker.status(),**counts)
                    tracker.checkpoint(report,now-started,counts,'running')
                # Sample simulated time, independent of CPU speed.
                if force or e.t-last_hist>=hist_step:
                    last_hist=e.t
                    point={'t':e.t,'values':{p.name:round(p.market_equity(e.books,e.t)[0],4) for p in e.portfolios}}
                    with self.lock: self.state['history']=(self.state['history']+[point])[-1200:]
            def handle(r):
                if r.get('type')=='feed_status':
                    with self.lock:
                        previous=self.state.get('feed_health') or {}
                        health={k:v for k,v in r.items() if k not in ('type','t')}
                        health['updated_at']=r.get('t')
                        self.state['feed_health']=health
                    if previous.get('status')!=health.get('status') or previous.get('reconnects')!=health.get('reconnects'):
                        tracker.event({'type':'feed_health','t':r.get('t'),'status':health.get('status'),
                                       'connected':health.get('connected'),'reconnects':health.get('reconnects'),
                                       'last_error':health.get('last_error')})
                    publish()
                    return
                with self.lock:
                    new=self.requested_policy; self.requested_policy=None
                    if new is not None:
                        e.set_policy(new); tracker.record({'type':'policy','t':e.t,'policy':new}); self.state.update(policy=new,requested_policy=None)
                if r['type']=='book' and r['asset'] not in e.subscribed: return
                if r['type']=='resolution' and r['winner'] not in e.subscribed: return
                if r['type']=='book': counts['book_updates']+=1
                if r['type']=='gap': counts['feed_gaps']+=1
                # Record only newly accepted resolutions, independent of whether any position was open.
                is_result=r['type']=='resolution' and r['market'] not in e.resolution_winners
                tracker.record(r); run_record(e,r)
                if is_result and e.resolution_winners.get(r['market'])==r['winner']:
                    m=e.markets.get(r['winner'])
                    if m is not None:
                        row={'type':'event_result','t':r['t'],'clock':'elapsed' if mode=='demo' else 'unix','market':m.market,'event':m.event,'game':m.game,'kind':m.kind,'title':m.title,'outcome':m.outcome}
                        tracker.event(row)
                        with self.lock:
                            self.state['event_results']=(self.state['event_results']+[row])[-200:]
                            self.state['event_results_total']+=1
                if r['type'] in ('catalog','resolution'):
                    with self.lock:
                        self.state['markets']=[asdict(e.markets[a]) for a in sorted(e.subscribed)]
                        self.state['entry_assets']=sorted(e.entry_assets-e.resolved)
                        if mode=='live': self.state['message']='Виртуальная торговля · автообновление рынков' if e.subscribed else 'Ожидание новых матчей'
                publish()
            if mode=='demo':
                for r in records:
                    if stop.is_set(): break
                    handle(r)
            else:
                async def run():
                    task=asyncio.create_task(stream(ms,seconds,handle,refresh=lambda:discover(False,limit=limit,games=games,kinds=kinds),plan=lambda found,t:e.catalog_plan(found,limit,t),interval=60,reconcile=lambda snapshot:reconcile_resolutions(snapshot),reconcile_interval=30))
                    try:
                        while not task.done() and not stop.is_set(): await asyncio.sleep(.1)
                        if stop.is_set() and not task.done(): task.cancel()
                        await task
                    except asyncio.CancelledError:
                        if not stop.is_set(): raise
                asyncio.run(run())
            publish(True)
            if mode=='live' and counts['book_updates']==0 and not stop.is_set(): raise RuntimeError('Ни одного обновления стакана; live-проверка не состоялась.')
        except Exception as exc:
            failed=str(exc)
        finally:
            report=e.report() if e else None
            status='error' if failed else 'stopped' if stop.is_set() else 'finished'
            if report:
                with self.lock: report.update(event_results=self.state['event_results'].copy(),event_results_total=self.state['event_results_total'],feed_health=self.state.get('feed_health'))
                report.update(config=asdict(cfg),source=mode,**counts)
                try:
                    if tracker:
                        tracker.checkpoint(report,time.monotonic()-started,counts,status,force=True)
                        report['tracking']=tracker.status()
                    else: atomic_report(path/'report.json',report)
                except OSError as exc: failed=f'Не удалось сохранить отчёт: {exc}'; status='error'
            if tracker: tracker.close()
            with self.lock:
                self.state.update(status=status,message=failed or ('Остановлено; открытые позиции сохранены в отчёте' if stop.is_set() else f'Сессия завершена по таймеру ({seconds} с); незакрытые позиции остаются в отчёте'),report=report,elapsed=time.monotonic()-started,tracking=report.get('tracking') if report else None,**counts)
    def archive(self):
        rows=[]
        for p in sorted(self.root.glob('*/report.json'),key=lambda p:p.stat().st_mtime,reverse=True)[:100]:
            if not re.fullmatch(r'(live|demo|replay)-[a-f0-9]+',p.parent.name): continue
            try:
                r=json.loads(p.read_text(encoding='utf-8')); status=r.get('status','finished')
                with self.lock:
                    active=p.parent.name==self.state.get('run_id') and self.state['status'] in ('starting','running','stopping')
                if status=='running' and not active: status='interrupted'
                rows.append({'id':p.parent.name,'status':status,'source':r.get('source'),'started_at':r.get('started_at',p.stat().st_mtime),'elapsed':r.get('elapsed'),'tracking':r.get('tracking'),'strategies':[{k:x.get(k) for k in ('strategy','equity_market','realized_pnl','closed','wins','max_drawdown')} for x in r.get('strategies',[])],'files':[n for n in ('report.json','timeline.csv','events.jsonl','tape.jsonl','session.json') if (p.parent/n).is_file()]})
            except (OSError,ValueError,TypeError): continue
        return rows

HTML=Path(__file__).with_name('dashboard.html')
FRONTEND=Path(__file__).resolve().parent.parent/'frontend'/'out'
class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup(); self.connection.settimeout(5)
    def log_message(self,*args): pass
    def reply(self,status,data,mime='application/json',csp=None):
        body=json.dumps(data,ensure_ascii=False,allow_nan=False).encode() if mime=='application/json' else data
        self.send_response(status); self.send_header('Content-Type',mime); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Content-Security-Policy',csp or "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"); self.end_headers(); self.wfile.write(body)
    def trusted(self):
        host=self.headers.get('Host',''); expected=f'127.0.0.1:{self.server.server_port}'; origin=self.headers.get('Origin')
        return host==expected and (not origin or origin=='http://'+expected)
    def do_GET(self):
        if not self.trusted(): return self.reply(403,{'error':'Local access only'})
        app=self.server.app
        route=urlsplit(self.path).path
        if route=='/legacy':
            return self.reply(200,HTML.read_bytes(),'text/html; charset=utf-8',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'self'; base-uri 'none'")
        if route=='/' and not (FRONTEND/'index.html').is_file():
            return self.reply(200,HTML.read_bytes(),'text/html; charset=utf-8')
        if route=='/' or route.startswith('/_next/') or route=='/favicon.ico':
            root=FRONTEND.resolve()
            relative='index.html' if route=='/' else unquote(route).lstrip('/')
            f=(root/relative).resolve()
            if not f.is_relative_to(root) or not f.is_file(): return self.reply(404,{'error':'Not found'})
            mime=mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
            return self.reply(200,f.read_bytes(),mime,"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data: blob:; font-src 'self' data:; frame-src 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'")
        if self.path=='/api/state': return self.reply(200,app.snapshot())
        if self.path=='/api/archive': return self.reply(200,app.archive())
        match=re.fullmatch(r'/api/archive/((?:live|demo|replay)-[a-f0-9]+)/(report\.json|timeline\.csv|events\.jsonl|tape\.jsonl|session\.json)',self.path)
        if match:
            p=app.root/match[1]/match[2]
            if not p.is_file() or p.is_symlink() or p.parent.is_symlink(): return self.reply(404,{'error':'Not found'})
            with p.open('rb') as f:
                size=os.fstat(f.fileno()).st_size
                self.send_response(200); self.send_header('Content-Type','application/octet-stream'); self.send_header('Content-Disposition',f'attachment; filename="{match[1]}-{match[2]}"'); self.send_header('Content-Length',str(size)); self.end_headers()
                while size:
                    data=f.read(min(size,65536))
                    if not data: break
                    self.wfile.write(data); size-=len(data)
            return
        if self.path=='/api/config': return self.reply(200,asdict(Config(rank_window=.25)))
        return self.reply(404,{'error':'Not found'})
    def do_POST(self):
        if not self.trusted() or self.headers.get('Content-Type','').split(';')[0]!='application/json': return self.reply(403,{'error':'Local JSON only'})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=32768: raise ValueError('Invalid request size')
            data=json.loads(self.rfile.read(n));
            if not isinstance(data,dict): raise ValueError('Object required')
            if self.path=='/api/start': return self.reply(200,self.server.app.start(data))
            if self.path=='/api/scan': return self.reply(200,self.server.app.scan(data))
            if self.path=='/api/control': return self.reply(200,self.server.app.control(data))
            if self.path=='/api/stop': return self.reply(200,self.server.app.stop())
            return self.reply(404,{'error':'Not found'})
        except (ValueError,TypeError,KeyError) as exc: return self.reply(400,{'error':str(exc)})
        except (RuntimeError,OSError) as exc: return self.reply(502,{'error':str(exc)})

def serve(port=8765,root='runs',open_browser=True,legacy=False):
    with ThreadingHTTPServer(('127.0.0.1',port),Handler) as server:
        server.app=Dashboard(root); url=f'http://127.0.0.1:{server.server_port}'
        print(f'PAPER ONLY | {url}',flush=True)
        if open_browser: webbrowser.open(url+('/legacy' if legacy else ''))
        try: server.serve_forever()
        except KeyboardInterrupt:
            server.app.stop()
            if server.app.thread: server.app.thread.join(timeout=20)
            print('Stopped dashboard.')
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--port',type=int,default=8765); p.add_argument('--out',default='runs'); p.add_argument('--no-browser',action='store_true'); p.add_argument('--legacy',action='store_true'); a=p.parse_args(); serve(a.port,a.out,not a.no_browser,a.legacy)
