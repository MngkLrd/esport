"""Public market discovery and normalized book tape. No authenticated endpoints."""
import asyncio, gzip, json, time, re, math, random, urllib.request, urllib.parse, urllib.error, logging, threading, queue
from dataclasses import asdict
from .core import Market, Book, levels

GAMMA='https://gamma-api.polymarket.com/events/keyset'
GAMMA_MARKETS='https://gamma-api.polymarket.com/markets'
WS='wss://ws-subscriptions-clob.polymarket.com/ws/market'
LOG=logging.getLogger(__name__)

def arr(x):
    if isinstance(x,str): x=json.loads(x)
    return x if isinstance(x,list) else []

def num(x,default=0):
    try:
        v=float(x); return v if math.isfinite(v) else default
    except (ValueError,TypeError): return default

ESPORTS=('CS2','LoL','Dota 2','Valorant')
SPORTS=('Football','Basketball','Tennis','Hockey')
GAMES=ESPORTS+SPORTS
TAGS={
 'CS2':('counter-strike-2','cs2'), 'LoL':('league-of-legends','lol','lck','lpl','lec','lcs'),
 'Dota 2':('dota-2','dota2'), 'Valorant':('valorant','vct'),
 'Football':('soccer','football','epl','uefa-champions-league'),
 'Basketball':('basketball','nba','wnba','ncaab'),
 'Tennis':('tennis','atp','wta'), 'Hockey':('hockey','nhl','ice-hockey')}
PATTERNS={
 'CS2':r'\b(?:cs2|csgo|counter[- ]strike(?: 2)?)\b',
 'Dota 2':r'\b(?:dota[- ]?2?|dota2)\b',
 'LoL':r'\b(?:lol|league[- ]of[- ]legends|lck|lpl|lec|lcs|lta|lcp)\b',
 'Valorant':r'\b(?:valorant|vct)\b',
 'Football':r'\b(?:soccer|association football|epl|premier[- ]league|la[- ]liga|bundesliga|serie[- ]a|ligue[- ]1|uefa|ucl|mls|fifa)\b',
 'Basketball':r'\b(?:basketball|nba|wnba|ncaab|ncaamb|euroleague)\b',
 'Tennis':r'\b(?:tennis|atp|wta|challenger[- ]tour)\b',
 'Hockey':r'\b(?:ice[- ]hockey|hockey|nhl|ahl|khl)\b'}

def game_of(e):
    tags=' '.join(str(t.get('slug',''))+' '+str(t.get('label','')) for t in (e.get('tags') or []) if isinstance(t,dict))
    series=' '.join(str(t.get('slug',''))+' '+str(t.get('title','')) for t in (e.get('series') or []) if isinstance(t,dict))
    text=' '.join(str(e.get(k) or '') for k in ('slug','title','seriesSlug','ticker','sport'))+' '+tags+' '+series
    for game,pattern in PATTERNS.items():
        if re.search(pattern,text,re.I): return game
    return None

def parse_events(events,include_scheduled=False):
    candidates=[]
    for e in events:
        game=game_of(e); live=e.get('live') is True or str(e.get('gameStatus','')).lower() in ('live','inprogress','in_progress')
        if not game or e.get('active') is False or e.get('closed') or e.get('ended') or (not live and not include_scheduled): continue
        for m in e.get('markets') or []:
            if m.get('closed') or m.get('active') is False or m.get('acceptingOrders') is False or m.get('enableOrderBook') is False: continue
            if m.get('ended') is True: continue
            q=str(m.get('question') or ''); typ=str(m.get('sportsMarketType') or '').lower().replace('-','_'); slug=str(m.get('slug') or '').lower()
            if re.search(r'\b(?:handicap|spread|total|over/under|kills|rounds|correct score|first blood)\b',q,re.I): continue
            # Explicit classification only; do not treat any arbitrary map prop as a winner.
            if game in ESPORTS and (typ in ('map_winner','game_winner','child_moneyline','map_moneyline') or re.search(r'\b(?:map|game)\s*\d+\s*(?:winner|moneyline)|\b(?:winner|win)\s*(?:of\s*)?(?:map|game)\s*\d+',q,re.I)): kind='map'
            elif typ in ('moneyline','match_winner') or (re.search(r'\b(?:match|series)\s+winner\b',q,re.I) or re.search(r'\b(?:map|game)[-_]?\d+[-_]?(?:winner|moneyline)',slug) is None and re.search(r'\bmoneyline\b',slug)): kind='match'
            else: continue
            try: ids=arr(m.get('clobTokenIds')); outcomes=arr(m.get('outcomes'))
            except (ValueError,TypeError): continue
            if len(ids)!=2 or len(set(map(str,ids)))!=2 or len(outcomes)!=2 or not all(ids) or not m.get('conditionId') or not e.get('id'): continue
            rate=0. if m.get('feesEnabled') is False else .03 if m.get('feeType') in ('sports_fees_v2','sports_fees_nfl_cfb_oct26') else .05
            schedule=m.get('feeSchedule') or {}
            if m.get('feesEnabled') is not False and isinstance(schedule,dict):
                if schedule.get('exponent') is not None and num(schedule['exponent'],-1)!=1: continue
                if schedule.get('rate') is not None: rate=num(schedule['rate'],-1)
            if not 0<=rate<=1: continue
            market_live=m.get('live')
            is_live=live and market_live is not False
            if not is_live and not include_scheduled: continue
            scope='market_flag' if market_live is True and is_live else 'event_only' if is_live else 'scheduled_or_unknown'
            ms=[Market(str(a),str(e['id']),str(m['conditionId']),game,kind,q,str(o),rate,max(0,num(m.get('orderMinSize'))),is_live,scope) for a,o in zip(ids,outcomes)]
            candidates.append((kind=='map',num(m.get('liquidityClob') or m.get('liquidity')),num(m.get('volume24hr')),ms))
    candidates.sort(key=lambda c:c[:3],reverse=True)
    out={}
    for *_,ms in candidates:
        for m in ms: out.setdefault(m.asset,m)
    return list(out.values())

def _response_bytes(response):
    raw=response.read()
    headers=getattr(response,'headers',{}) or {}
    encoding=headers.get('Content-Encoding','').strip().lower()
    if encoding=='gzip' or (not encoding and raw.startswith(b'\x1f\x8b')):
        try: return gzip.decompress(raw)
        except (OSError, EOFError) as exc: raise ValueError('invalid gzip response from Gamma') from exc
    if encoding not in ('','identity'): raise ValueError(f'unsupported Gamma Content-Encoding: {encoding}')
    return raw

def _event_page(params):
    url=GAMMA+'?'+urllib.parse.urlencode(params)
    request=urllib.request.Request(url,headers={'Accept':'application/json','Accept-Encoding':'gzip','User-Agent':'EsportsQuantResearch/0.1.8'})
    try:
        with urllib.request.urlopen(request,timeout=15) as response:
            data=json.loads(_response_bytes(response))
    except urllib.error.HTTPError as exc:
        try: body=_response_bytes(exc)[:500].decode('utf-8',errors='replace')
        except (ValueError,OSError) as decode_error: body=str(decode_error)
        raise RuntimeError(f'HTTP {exc.code} {exc.reason}: {body}') from exc
    if not isinstance(data,dict) or not isinstance(data.get('events'),list):
        raise ValueError('unexpected Gamma keyset response: expected events array')
    if any(not isinstance(e,dict) or not e.get('id') for e in data['events']):
        raise ValueError('invalid event metadata in Gamma response')
    cursor=data.get('next_cursor')
    if cursor is not None and not isinstance(cursor,str):
        raise ValueError('invalid Gamma cursor')
    return data['events'],cursor

def discovery_tags(games):
    games=GAMES if games is None else games
    tags=['esports'] if any(g in ESPORTS for g in games) else []
    return tuple(dict.fromkeys(tags+[tag for g in games for tag in TAGS[g]]))

def discover(include_scheduled=False,pages=3,limit=60, games=None, kinds=None):
    events={}; failures=[]; successful=0
    for tag in discovery_tags(games):
        params=dict(tag_slug=tag,closed='false',limit=100,order='id',ascending='false')
        if not include_scheduled: params['live']='true'
        seen=set()
        try:
            for i in range(pages):
                batch,cursor=_event_page(params)
                successful+=1
                for e in batch: events[str(e['id'])]=e
                if not cursor: break
                if cursor in seen: raise ValueError('repeated Gamma pagination cursor')
                seen.add(cursor); params['after_cursor']=cursor
        except Exception as exc:
            failures.append(f'{tag}: {exc}'); LOG.warning('%s',failures[-1])
    if not successful:
        raise RuntimeError('Discovery failed: '+ '; '.join(failures))
    if failures:
        raise RuntimeError('Discovery incomplete; refusing a partial catalogue: '+ '; '.join(failures))
    candidates=[m for m in parse_events(list(events.values()),include_scheduled) if (games is None or m.game in games) and (kinds is None or m.kind in kinds)]
    # Keep both outcomes together. Reserve at least one pair per represented game/type
    # if capacity permits, then fill remaining slots in metadata-ranked order.
    grouped={}
    for m in candidates: grouped.setdefault(m.market,[]).append(m)
    pairs=[p for p in grouped.values() if len(p)==2 and len({m.asset for m in p})==2]
    capacity=max(1,limit//2); selected=[]; buckets=set()
    for pair in pairs:
        bucket=(pair[0].game,pair[0].kind)
        if bucket not in buckets and len(selected)<capacity:
            selected.append(pair); buckets.add(bucket)
    chosen={p[0].market for p in selected}
    for pair in pairs:
        if len(selected)>=capacity: break
        if pair[0].market not in chosen:
            selected.append(pair); chosen.add(pair[0].market)
    result=[m for pair in selected for m in pair]
    LOG.info('Gamma: %d pages, %d unique events, %d eligible outcome tokens',successful,len(events),len(result))
    return result

def reconcile_resolutions(markets,batch_size=50):
    """Return only unambiguous binary settlements confirmed by Gamma's closed-market prices."""
    if type(batch_size) is not int or not 1<=batch_size<=100:
        raise ValueError('batch_size must be between 1 and 100')
    grouped={}
    for market in markets:
        grouped.setdefault(str(market.market),set()).add(str(market.asset))
    conditions=sorted(k for k,v in grouped.items() if len(v)==2)
    if not conditions:
        return []
    resolved=[]
    for offset in range(0,len(conditions),batch_size):
        batch=conditions[offset:offset+batch_size]
        params=[('closed','any'),('limit',str(len(batch)))]+[('condition_ids',condition) for condition in batch]
        request=urllib.request.Request(
            GAMMA_MARKETS+'?'+urllib.parse.urlencode(params),
            headers={'Accept':'application/json','Accept-Encoding':'gzip',
                     'User-Agent':'EsportsQuantResearch/0.3.6'},
        )
        try:
            with urllib.request.urlopen(request,timeout=15) as response:
                records=json.loads(_response_bytes(response))
        except urllib.error.HTTPError as exc:
            try: body=_response_bytes(exc)[:500].decode('utf-8',errors='replace')
            except (ValueError,OSError) as decode_error: body=str(decode_error)
            raise RuntimeError(f'Gamma resolution HTTP {exc.code} {exc.reason}: {body}') from exc
        if not isinstance(records,list):
            raise ValueError('unexpected Gamma market response: expected an array')
        for record in records:
            if not isinstance(record,dict):
                continue
            condition=str(record.get('conditionId') or '')
            expected=grouped.get(condition)
            if not expected or not (record.get('closed') is True or str(record.get('closed')).lower()=='true'):
                continue
            token_ids=[str(x) for x in arr(record.get('clobTokenIds'))]
            prices=[num(x,-1) for x in arr(record.get('outcomePrices'))]
            if len(token_ids)!=2 or len(set(token_ids))!=2 or set(token_ids)!=expected or len(prices)!=2:
                continue
            if any(not 0<=price<=1 for price in prices):
                continue
            winners=[token for token,price in zip(token_ids,prices) if price>=.999]
            losers=[token for token,price in zip(token_ids,prices) if price<=.001]
            if len(winners)==1 and len(losers)==1:
                resolved.append({'type':'resolution','t':time.time(),'market':condition,
                                 'winner':winners[0],'source':'gamma_reconciliation'})
    return resolved

def timestamp(x):
    try:
        n=float(x); return (n/1000 if n>1e11 else n) if math.isfinite(n) else None
    except (ValueError,TypeError):
        try:
            from datetime import datetime
            return datetime.fromisoformat(x.replace('Z','+00:00')).timestamp()
        except (ValueError,TypeError,AttributeError): return None

class Decoder:
    def __init__(self,allowed=None): self.books={}; self.allowed=allowed
    def decode(self,raw,t):
        if isinstance(raw,list):
            for x in raw: yield from self.decode(x,t)
            return
        if not isinstance(raw,dict): return
        kind=raw.get('event_type') or raw.get('type'); x=raw.get('payload',raw); src=timestamp(x.get('timestamp'))
        if kind=='market_resolved':
            yield {'type':'resolution','t':t,'market':x.get('market') or x.get('conditionId'),'winner':x.get('winning_asset_id') or x.get('winningAssetId')}; return
        if kind=='book':
            a=str(x.get('asset_id') or x.get('assetId')); old=self.books.get(a)
            if self.allowed is not None and a not in self.allowed: return
            if old and src is not None and old.source is not None and src<old.source: return
            if old and src is None: src=old.source
            if not isinstance(x.get('bids'),list) or not isinstance(x.get('asks'),list): raise ValueError('Incomplete book snapshot')
            b=Book(levels(x['bids']),levels(x['asks']),t,src,True)
            if old and old.source==b.source and old.bids==b.bids and old.asks==b.asks: return
            self.books[a]=b
            yield self.record(a,b); return
        if kind=='price_change':
            changed=set()
            for r in x.get('price_changes',x.get('priceChanges',[])):
                a=str(r.get('asset_id') or r.get('assetId')); b=self.books.get(a)
                if not b or not b.ready or (src is not None and b.source is not None and src<b.source): continue
                p,q=num(r.get('price'),-1),num(r.get('size'),-1); side=str(r.get('side')).upper()
                if not 0<p<1 or q<0 or side not in ('BUY','SELL'): continue
                d=b.bids if side=='BUY' else b.asks
                if src is None and d.get(p,0)==q: continue
                if q==0: d.pop(p,None)
                else: d[p]=q
                b.t=t; b.source=src if src is not None else b.source; changed.add(a)
            for a in sorted(changed):
                b=self.books[a]; yield self.record(a,b)
    @staticmethod
    def record(a,b): return {'type':'book','asset':a,'t':b.t,'source':b.source,'bids':list(b.bids.items()),'asks':list(b.asks.items())}

async def stream(markets,seconds,handle,*,refresh=None,plan=None,interval=60,
                reconcile=None,reconcile_interval=30,heartbeat_interval=9.,idle_timeout=30.,
                stable_after=30.,backoff_initial=1.,backoff_max=30.,backoff_jitter=.2):
    """Run the CLOB feed with application heartbeat, silent-socket watchdog and safe recovery."""
    import websockets
    from websockets.exceptions import WebSocketException
    if heartbeat_interval<=0 or idle_timeout<=heartbeat_interval:
        raise ValueError('idle_timeout must be greater than heartbeat_interval')
    if reconcile is not None and reconcile_interval<=0:
        raise ValueError('reconcile_interval must be positive')
    start=time.monotonic(); wall=time.time(); end=start+seconds
    backoff=backoff_initial
    def clock(): return wall+(time.monotonic()-start)
    last_tick=start; current={m.asset:m for m in markets}
    results=queue.SimpleQueue(); scanning=False; next_scan=start+interval
    resolution_results=queue.SimpleQueue(); reconciling=False
    next_reconcile=start+reconcile_interval
    resolved_markets=set()
    connection_attempts=connections=reconnects=0
    connected_since=None; last_message_at=last_book_at=last_pong_at=None
    ping_rtt_ms=None; last_error=None; last_reconciliation_error=None
    last_reconciliation_at=None; resolution_checks=reconciled_resolutions=reconciliation_errors=0
    last_health_emit=0.

    def emit_health(status=None,force=False,backoff_seconds=0.):
        nonlocal last_health_emit
        now=time.monotonic()
        if not force and now-last_health_emit<5.:
            return
        last_health_emit=now
        current_status=status or ('connected' if connected_since is not None else 'waiting_for_markets' if not current else 'disconnected')
        handle({'type':'feed_status','t':clock(),'status':current_status,
                'connected':connected_since is not None,'connected_since':connected_since,
                'connection_attempts':connection_attempts,'connections':connections,
                'reconnects':reconnects,'last_message_at':last_message_at,
                'last_book_at':last_book_at,'last_pong_at':last_pong_at,
                'ping_rtt_ms':ping_rtt_ms,'backoff_seconds':round(backoff_seconds,2),
                'last_error':last_error,'resolution_checks':resolution_checks,
                'reconciled_resolutions':reconciled_resolutions,
                'reconciliation_errors':reconciliation_errors,
                'last_reconciliation_at':last_reconciliation_at,
                'last_reconciliation_error':last_reconciliation_error})

    def scan():
        try: results.put((True,refresh()))
        except Exception as exc: results.put((False,str(exc)))

    def poll():
        nonlocal scanning,next_scan,current
        if refresh is None:
            return False
        now=time.monotonic()
        if scanning:
            try: ok,payload=results.get_nowait()
            except queue.Empty: return False
            scanning=False; next_scan=now+interval
            if not ok:
                LOG.warning('Catalog refresh failed: %s',payload)
                handle({'type':'scan_error','t':clock(),'error':payload})
                return False
            record=plan(payload,clock())
            handle(record)
            current={m.asset:m for m in (Market(**x) for x in record['markets'])}
            return True
        if now>=next_scan:
            scanning=True
            threading.Thread(target=scan,daemon=True,name='catalog-discovery').start()
        return False

    def resolution_scan(snapshot):
        try: resolution_results.put((True,reconcile(snapshot)))
        except Exception as exc: resolution_results.put((False,str(exc)))

    def poll_reconciliations():
        nonlocal reconciling,next_reconcile,resolution_checks,reconciled_resolutions
        nonlocal reconciliation_errors,last_reconciliation_at,last_reconciliation_error
        if reconcile is None:
            return
        if reconciling:
            try: ok,payload=resolution_results.get_nowait()
            except queue.Empty: payload=None; ok=None
            if ok is not None:
                reconciling=False
                resolution_checks+=1
                last_reconciliation_at=clock()
                if not ok:
                    reconciliation_errors+=1
                    last_reconciliation_error=str(payload)
                    LOG.warning('Resolution reconciliation failed: %s',payload)
                else:
                    last_reconciliation_error=None
                    for row in payload or []:
                        market=str(row.get('market') or '')
                        if not market or market in resolved_markets:
                            continue
                        resolved_markets.add(market)
                        handle({**row,'t':clock(),'source':'gamma_reconciliation'})
                        reconciled_resolutions+=1
                emit_health(force=True,backoff_seconds=backoff)
        now=time.monotonic()
        if not reconciling and current and now>=next_reconcile:
            next_reconcile=now+reconcile_interval
            snapshot=[m for m in current.values() if m.market not in resolved_markets]
            if snapshot:
                reconciling=True
                threading.Thread(target=resolution_scan,args=(snapshot,),daemon=True,
                                 name='market-resolution-reconcile').start()

    def tick():
        nonlocal last_tick
        if time.monotonic()-last_tick>=1:
            handle({'type':'tick','t':clock()})
            last_tick=time.monotonic()

    try:
        while time.monotonic()<end:
            poll()
            poll_reconciliations()
            tick()
            if not current:
                emit_health('waiting_for_markets',backoff_seconds=backoff)
                await asyncio.sleep(min(.25,max(0,end-time.monotonic())))
                continue

            subscribed=set(current)
            decoder=Decoder(subscribed)
            connected_mono=None
            intentional_close=False
            connection_attempts+=1
            emit_health('connecting',force=True,backoff_seconds=backoff)
            try:
                async with websockets.connect(
                    WS,open_timeout=10,close_timeout=2,max_size=8*1024*1024,
                    ping_interval=None,
                ) as ws:
                    connected_mono=time.monotonic()
                    connected_since=clock()
                    connections+=1
                    last_inbound=connected_mono
                    last_ping=connected_mono
                    last_ping_sent=None
                    last_error=None
                    await ws.send(json.dumps({'assets_ids':sorted(subscribed),'type':'market','custom_feature_enabled':True}))
                    emit_health('connected',force=True,backoff_seconds=backoff)

                    while time.monotonic()<end:
                        tick()
                        poll_reconciliations()
                        if poll():
                            target=set(current)
                            removed=subscribed-target
                            added=target-subscribed
                            if removed:
                                await ws.send(json.dumps({'assets_ids':sorted(removed),'operation':'unsubscribe'}))
                                for asset in removed:
                                    decoder.books.pop(asset,None)
                            if added:
                                await ws.send(json.dumps({'assets_ids':sorted(added),'operation':'subscribe',
                                                          'custom_feature_enabled':True,'initial_dump':True}))
                            subscribed=target
                            decoder.allowed=subscribed
                            if not subscribed:
                                intentional_close=True
                                break

                        now=time.monotonic()
                        if now-last_inbound>idle_timeout:
                            raise RuntimeError(f'No inbound CLOB frames for {idle_timeout:.0f}s; reconnecting')
                        if now-last_ping>=heartbeat_interval:
                            await ws.send('PING')
                            last_ping=now
                            last_ping_sent=now

                        idle_remaining=max(.01,idle_timeout-(now-last_inbound))
                        timeout=min(.5,idle_remaining,max(.01,end-now))
                        try:
                            msg=await asyncio.wait_for(ws.recv(),timeout=timeout)
                        except asyncio.TimeoutError:
                            emit_health(backoff_seconds=backoff)
                            continue

                        received=time.monotonic()
                        last_inbound=received
                        last_message_at=clock()
                        if isinstance(msg,bytes):
                            msg=msg.decode('utf-8')
                        if msg=='PONG':
                            last_pong_at=clock()
                            if last_ping_sent is not None:
                                ping_rtt_ms=round(max(0.,received-last_ping_sent)*1000.,2)
                                last_ping_sent=None
                            emit_health(backoff_seconds=backoff)
                            continue
                        if msg=='PING':
                            await ws.send('PONG')
                            emit_health(backoff_seconds=backoff)
                            continue

                        try:
                            records=list(decoder.decode(json.loads(msg),clock()))
                        except (ValueError,TypeError,KeyError,AttributeError) as exc:
                            LOG.warning('invalid frame, reconnecting: %s',exc)
                            raise RuntimeError('invalid feed frame') from exc
                        for record in records:
                            if record['type']=='resolution':
                                if record['winner'] not in subscribed:
                                    continue
                                resolved_markets.add(str(record['market']))
                            elif record['type']=='book':
                                last_book_at=clock()
                            handle(record)
                        emit_health(backoff_seconds=backoff)

                if time.monotonic()<end and subscribed and not intentional_close:
                    raise RuntimeError('WebSocket closed by remote host')
                connected_since=None
                emit_health('session_finished' if time.monotonic()>=end else 'waiting_for_markets',
                            force=True,backoff_seconds=backoff)

            except (OSError,RuntimeError,asyncio.TimeoutError,WebSocketException) as exc:
                uptime=time.monotonic()-connected_mono if connected_mono is not None else 0.
                connected_since=None
                reconnects+=1
                last_error=f'{type(exc).__name__}: {exc}'
                LOG.warning('feed gap: %s',last_error)
                handle({'type':'gap','t':clock(),'error':last_error})
                if reconcile is not None:
                    next_reconcile=min(next_reconcile,time.monotonic()+1.)
                emit_health('reconnecting',force=True,backoff_seconds=backoff)
                if uptime>=stable_after:
                    backoff=backoff_initial
                delay=backoff*random.uniform(max(0.,1.-backoff_jitter),1.+backoff_jitter)
                await asyncio.sleep(min(delay,max(0.,end-time.monotonic())))
                backoff=min(backoff_max,max(backoff_initial,backoff*2.))

    finally:
        connected_since=None
        emit_health('session_finished',force=True,backoff_seconds=backoff)
        handle({'type':'tick','t':clock()})
