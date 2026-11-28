"""Public market discovery and normalized book tape. No authenticated endpoints."""
import asyncio, gzip, json, time, re, math, urllib.request, urllib.parse, urllib.error, logging, threading, queue
from dataclasses import asdict
from .core import Market, Book, levels

GAMMA='https://gamma-api.polymarket.com/events/keyset'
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
    if failures: LOG.warning('Discovery incomplete: %d tag queries failed',len(failures))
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

async def stream(markets,seconds,handle,*,refresh=None,plan=None,interval=60):
    import websockets
    from websockets.exceptions import WebSocketException
    start=time.monotonic(); wall=time.time(); end=start+seconds; backoff=1
    def clock(): return wall+(time.monotonic()-start)
    last_tick=start; current={m.asset:m for m in markets}; results=queue.SimpleQueue(); scanning=False; next_scan=start+interval
    def scan():
        try: results.put((True,refresh()))
        except Exception as exc: results.put((False,str(exc)))
    def poll():
        nonlocal scanning,next_scan,current
        if refresh is None: return False
        now=time.monotonic()
        if scanning:
            try: ok,payload=results.get_nowait()
            except queue.Empty: return False
            scanning=False; next_scan=now+interval
            if not ok:
                LOG.warning('Catalog refresh failed: %s',payload)
                handle({'type':'scan_error','t':clock(),'error':payload}); return False
            record=plan(payload,clock()); handle(record)
            current={m.asset:m for m in (Market(**x) for x in record['markets'])}
            return True
        if now>=next_scan:
            scanning=True; threading.Thread(target=scan,daemon=True,name='catalog-discovery').start()
        return False
    def tick():
        nonlocal last_tick
        if time.monotonic()-last_tick>=1:
            handle({'type':'tick','t':clock()}); last_tick=time.monotonic()
    while time.monotonic()<end:
        poll(); tick()
        if not current:
            await asyncio.sleep(min(.25,max(0,end-time.monotonic()))); continue
        subscribed=set(current); decoder=Decoder(subscribed)
        try:
            async with websockets.connect(WS,open_timeout=10,close_timeout=2,max_size=8*1024*1024,ping_interval=None) as ws:
                await ws.send(json.dumps({'assets_ids':sorted(subscribed),'type':'market','custom_feature_enabled':True}))
                last_ping=time.monotonic(); backoff=1
                while time.monotonic()<end:
                    tick()
                    if poll():
                        target=set(current); removed=subscribed-target; added=target-subscribed
                        if removed:
                            await ws.send(json.dumps({'assets_ids':sorted(removed),'operation':'unsubscribe'}))
                            for a in removed: decoder.books.pop(a,None)
                        if added:
                            await ws.send(json.dumps({'assets_ids':sorted(added),'operation':'subscribe','custom_feature_enabled':True,'initial_dump':True}))
                        subscribed=target; decoder.allowed=subscribed
                        if not subscribed: break
                    if time.monotonic()-last_ping>=9:
                        await ws.send('PING'); last_ping=time.monotonic()
                    try: msg=await asyncio.wait_for(ws.recv(),timeout=min(.25 if refresh else 1,max(.01,end-time.monotonic())))
                    except asyncio.TimeoutError: continue
                    if msg in ('PONG','PING'): continue
                    t=clock()
                    try: records=list(decoder.decode(json.loads(msg),t))
                    except (ValueError,TypeError,KeyError,AttributeError) as exc:
                        LOG.warning('invalid frame, reconnecting: %s',exc); raise RuntimeError('invalid feed frame') from exc
                    for rec in records:
                        if rec['type']=='resolution' and rec['winner'] not in subscribed: continue
                        handle(rec)
        except (OSError,RuntimeError,asyncio.TimeoutError,WebSocketException) as exc:
            LOG.warning('feed gap: %s',exc); handle({'type':'gap','t':clock(),'error':str(exc)})
            await asyncio.sleep(min(backoff,max(0,end-time.monotonic()))); backoff=min(30,backoff*2)
    handle({'type':'tick','t':clock()})
