"""Deterministic, long-only PAPER execution. No wallet or private API."""
from dataclasses import dataclass, field, asdict
from collections import deque, defaultdict
import math, statistics, time
from decimal import Decimal, ROUND_HALF_UP
from .recovery import features as recovery_features, evaluate as recovery_evaluate, PROFILES
from .learning import OnlineLearner

EPS=1e-8
STRATEGIES=('momentum','reversal','imbalance')
RESEARCH_STRATEGIES=(*STRATEGIES,'fdm')

def validate_policy(policy,events=None):
    if not isinstance(policy,dict): raise ValueError("Invalid selection policy")
    default=policy.get("strategy","all"); allowed=policy.get("events"); overrides=policy.get("overrides",{})
    if default not in (*RESEARCH_STRATEGIES,"all"): raise ValueError("Invalid strategy")
    if allowed is not None and (not isinstance(allowed,list) or any(not isinstance(x,str) or not x or len(x)>200 for x in allowed)): raise ValueError("Invalid event selection")
    if not isinstance(overrides,dict) or any(not isinstance(k,str) or not k or len(k)>200 or v not in (*RESEARCH_STRATEGIES,"all") for k,v in overrides.items()): raise ValueError("Invalid strategy overrides")
    if events is not None and ((allowed is not None and not set(allowed)<=events) or not set(overrides)<=events): raise ValueError("Unknown event in selection")
    return {"strategy":default,"events":None if allowed is None else sorted(set(allowed)),"overrides":dict(overrides)}

def fee(q,p,rate):
    """Polymarket taker fee in USDC, rounded half-up to 5 decimals; amounts that round below 0.00001 USDC are zero."""
    raw=Decimal(str(q))*Decimal(str(rate))*Decimal(str(p))*(Decimal(1)-Decimal(str(p)))
    rounded=raw.quantize(Decimal('0.00001'),rounding=ROUND_HALF_UP)
    return float(rounded) if rounded>=Decimal('0.00001') else 0.

def levels(rows):
    out={}
    for r in rows:
        p,q=float(r['price']),float(r['size'])
        if not (math.isfinite(p) and math.isfinite(q) and 0<p<1 and q>=0): raise ValueError('Malformed book level')
        if p in out: raise ValueError('Duplicate book price')
        if q>0: out[p]=q
    return out

@dataclass(frozen=True)
class Market:
    asset: str
    event: str
    market: str
    game: str
    kind: str
    title: str
    outcome: str
    fee_rate: float=.05
    min_size: float=0
    live: bool=True
    live_scope: str="unverified"
    def __post_init__(self):
        if not (isinstance(self.fee_rate,(int,float)) and not isinstance(self.fee_rate,bool) and math.isfinite(self.fee_rate) and 0<=self.fee_rate<=1): raise ValueError("Invalid market fee rate")
        if not (isinstance(self.min_size,(int,float)) and not isinstance(self.min_size,bool) and math.isfinite(self.min_size) and self.min_size>=0): raise ValueError("Invalid market minimum size")

@dataclass
class Book:
    bids: dict=field(default_factory=dict)
    asks: dict=field(default_factory=dict)
    t: float=0
    source: float|None=None
    ready: bool=False
    def valid(self):
        return (self.ready and all(math.isfinite(p) and math.isfinite(q) and 0<p<1 and q>0 for d in (self.bids,self.asks) for p,q in d.items())
                and (not self.bids or not self.asks or max(self.bids)<min(self.asks)))
    def mid(self):
        if not self.valid() or not self.bids or not self.asks: return None
        b,a=max(self.bids),min(self.asks)
        return (a+b)/2 if b<a else None
    def fresh(self,t,limit):
        return self.valid() and 0<=t-self.t<=limit and (self.source is None or -2<=t-self.source<=limit)
    def depth(self,side,n=3):
        d=self.bids if side=='sell' else self.asks
        return sum(d[p] for p in sorted(d,reverse=side=='sell')[:n])

@dataclass
class Config:
    bank: float=100
    stake: float=5
    delay: float=3
    stale: float=5
    max_spread: float=.035
    depth_haircut: float=.25
    max_exposure: float=.20
    max_event: float=.05
    loss_limit: float=.10
    take: float=.12
    take_upside_fraction: float=.8
    stop: float=.15
    hold: float=60
    retry: float=3
    cooldown: float=15
    entry_ttl: float=10
    min_signal: float=.045
    lookback: float=15
    slippage: float=.002
    min_position: float=1
    replenishment: float=0
    sizing_mode: str='fixed'
    stake_min: float=1
    stake_max: float=10
    stake_percent: float=1
    fdm_side: str='both'
    fdm_finish: str='first'
    fdm_attempts: int=3
    fdm_attempt_decay: float=.8
    entry_cost_guard: float=.8
    fdm_model: str='legacy'
    # Zero preserves legacy replay behavior. Shipped UI/config enables ranking.
    rank_window: float=0
    rank_reserve: float=.25
    rank_high: float=.65
    def __post_init__(self):
        for name,value in asdict(self).items():
            if name in ('sizing_mode','fdm_side','fdm_finish','fdm_model'): continue
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
                raise ValueError(f'{name}: finite number required')
        rules=[(self.bank>0 and (self.sizing_mode!='fixed' or 0<self.stake<=self.bank),'bank/stake'),(self.delay>=0 and self.stale>0,'delay/stale'),(0<self.depth_haircut<=1 and 0<self.max_event<=self.max_exposure<=1,'exposure/depth'),(0<self.loss_limit<1 and 0<self.stop<=1 and self.take>0 and 0<self.take_upside_fraction<=1,'loss/stop/take/upside'),(self.retry>0 and self.hold>0 and self.cooldown>=0 and self.lookback>0,'timing'),(0<self.min_signal<1 and 0<self.max_spread<1 and 0<=self.slippage<1,'price settings'),(self.entry_ttl>=self.delay and 0<self.min_position<=(self.stake if self.sizing_mode=='fixed' else self.stake_min if self.sizing_mode=='score' else self.bank*self.stake_percent/100),'entry TTL/minimum')]
        rules.append((0<=self.replenishment<=1,"replenishment")); rules.append((self.fdm_model in ('legacy',*PROFILES),'FDM model'))
        rules.extend([(self.sizing_mode in ('fixed','score','percent'),'sizing mode'),(self.sizing_mode!='score' or 0<self.stake_min<=self.stake_max<=self.bank,'size range'),(self.sizing_mode!='percent' or 0<self.stake_percent<=100,'size percent'),(self.fdm_side in ('both','favorite','underdog'),'FDM side'),(self.fdm_finish in ('continuous','first','net'),'FDM finish'),(type(self.fdm_attempts) is int and 0<=self.fdm_attempts<=3,'FDM attempts'),(0<self.fdm_attempt_decay<=1,'FDM attempt decay'),(0<self.entry_cost_guard<=1,'entry cost guard')])
        rules.append((0<=self.rank_window<=min(2,self.stale) and 0<=self.rank_reserve<1 and 0<=self.rank_high<=1,'ranking settings'))
        for valid,name in rules:
            if not valid: raise ValueError(f'Invalid config: {name}')
    @classmethod
    def from_record(cls, values):
        """Load a saved config while preserving pre-0.3.3 FDM replay semantics."""
        if not isinstance(values,dict): raise ValueError('Saved config must be an object')
        data=dict(values)
        data.setdefault('fdm_attempts',0)
        data.setdefault('fdm_finish','continuous')
        data.setdefault('fdm_attempt_decay',1.0)
        return cls(**data)

def walk(book,side,rate,cfg,*,budget=0,qty=0,limit=None,consume=None):
    """Haircut visible depth. Slippage is an additional cash penalty, not a fictional fill price."""
    if not book.valid(): return 0.,0.,0.
    d=book.asks if side=='buy' else book.bids
    filled=cash=fees=0.; consumed=consume if consume is not None else {}
    for p in sorted(d,reverse=side=='sell'):
        if limit is not None and (p>limit+EPS if side=='buy' else p<limit-EPS): break
        unit=p+rate*p*(1-p)+cfg.slippage if side=='buy' else p-rate*p*(1-p)-cfg.slippage
        if unit<=0: continue
        avail=max(0,d[p]*cfg.depth_haircut-consumed.get((side,p),0))
        remaining=max(0,budget-cash) if side=='buy' else max(0,qty-filled)
        n=min(avail,remaining/unit) if side=='buy' else min(avail,remaining)
        if n<=EPS: continue
        commission=fee(n,p,rate); slip=n*cfg.slippage
        if side=='buy':
            total=n*p+commission+slip
            # Rounding can move the total a few micro-USDC above the cash budget.
            for _ in range(4):
                if total<=remaining+EPS: break
                n=max(0.,n-(total-remaining)/(p+rate*p*(1-p)+cfg.slippage)-1e-12)
                commission=fee(n,p,rate); slip=n*cfg.slippage; total=n*p+commission+slip
            if n<=EPS: continue
            cash+=total; fees+=commission+slip
        else:
            cash+=n*p-commission-slip; fees+=commission+slip
        filled+=n
        if consume is not None: consume[(side,p)]=consumed.get((side,p),0)+n
        if (budget-cash if side=='buy' else qty-filled)<=EPS: break
    return filled,cash,fees

@dataclass
class Position:
    asset: str
    qty: float
    cost: float
    opened: float
    signal: str=""
    score: float=0.
    strength: float=0.
    priority: float|None=None
    signal_mid: float|None=None
    signal_spread: float|None=None
    fee_rate: float=0.

@dataclass
class Order:
    asset: str
    side: str
    created: float
    due: float
    budget: float=0
    limit: float|None=None
    reason: str=''
    score: float=0.
    strength: float=0.
    priority: float|None=None
    signal_mid: float|None=None
    signal_spread: float|None=None
    fee_rate: float=0.

class Portfolio:
    def __init__(self,name,cfg,markets,emit):
        self.name=name; self.c=cfg; self.markets=markets; self.emit=emit
        self.cash=cfg.bank; self.pos={}; self.pending={}; self.cool={}; self.realized=0.; self.fees=0.
        self.peak=cfg.bank; self.dd=0.; self.halted=False; self.entries=0; self.exits=0; self.rejects=0
        self.wins=0; self.closed_cost=0.; self.closed_proceeds=0.; self.close_lat=[]; self.exit_started={}
        self.last_depth={}; self.depth_high=defaultdict(dict); self.last_market_close={}; self.settlements=0; self.round_trips=0; self.turnover_buy=0.; self.turnover_sell=0.; self.commission=0.; self.slippage_cost=0.; self.uncertain_entries=0; self.market_cycles=defaultdict(int)
        self.depth_used=defaultdict(dict); self.entry_lat=[]; self.exit_requests=0; self.partial_exits=0; self.failed_exits=0; self.position_pnl={}; self.mark=cfg.bank; self.risk_equity=cfg.bank; self.data_guard=False; self.last_exit_unit={}; self.last_mid={}; self.fdm_entries=defaultdict(int); self.fdm_last_budget=defaultdict(float); self.fdm_pnl=defaultdict(float); self.fdm_won=set(); self.cost_guard_rejects=0; self.entry_filters=defaultdict(int)
    def refresh_depth(self,a,b):
        # Optional sensitivity case: credit only increases at continuously visible levels.
        # Do not replenish on duplicate timestamps, disappearing levels, invalid books or gaps.
        if not self.c.replenishment: return
        previous=self.last_depth.get(a)
        if not b.fresh(b.t,self.c.stale):
            self.last_depth.pop(a,None); return
        if previous is not None and b.t<=previous.t: return
        if previous is not None and 0<b.t-previous.t<=self.c.stale and self.c.replenishment and b.source is not None and previous.source is not None and b.source>previous.source:
            used=self.depth_used[a]
            for side,current,old in [('buy',b.asks,previous.asks),('sell',b.bids,previous.bids)]:
                for price,size in current.items():
                    if price in old and size>old[price]:
                        key=(side,price)
                        # New all-time depth already increases walk capacity; credit only recovery below prior high.
                        recovered=max(0,min(size,self.depth_high[a].get(key,old[price]))-old[price])
                        used[key]=max(0,used.get(key,0)-recovered*self.c.depth_haircut*self.c.replenishment)
        for side,depth in [('buy',b.asks),('sell',b.bids)]:
            for price,size in depth.items():
                key=(side,price); self.depth_high[a][key]=max(size,self.depth_high[a].get(key,0))
        self.last_depth[a]=Book(dict(b.bids),dict(b.asks),b.t,b.source,b.ready)
    def quote(self,a,b,side,**kwargs):
        return walk(b,side,self.markets[a].fee_rate,self.c,consume=dict(self.depth_used[a]),**kwargs)
    def fill(self,a,b,side,**kwargs):
        return walk(b,side,self.markets[a].fee_rate,self.c,consume=self.depth_used[a],**kwargs)
    def log(self,t,kind,**kw): self.emit({'t':t,'strategy':self.name,'type':kind,**kw})
    def reserved(self): return sum(o.budget for o in self.pending.values() if o.side=='buy')
    def event_cost(self,event):
        return sum(p.cost for p in self.pos.values() if self.markets[p.asset].event==event)+sum(o.budget for o in self.pending.values() if o.side=='buy' and self.markets[o.asset].event==event)
    def equity(self,books,t):
        value=self.cash
        for a,p in self.pos.items():
            b=books.get(a)
            if b and b.fresh(t,self.c.stale): value+=self.quote(a,b,'sell',qty=p.qty)[1]
        return value # unavailable depth conservatively valued at zero
    def market_equity(self,books,t):
        value=self.cash; uncertain=0
        for a,p in self.pos.items():
            b=books.get(a)
            if b and b.fresh(t,self.c.stale) and b.mid() is not None:
                self.last_mid[a]=b.mid()
            else: uncertain+=1
            value+=p.qty*self.last_mid[a] if a in self.last_mid else p.cost
        return value,uncertain
    def risk(self,books,t):
        # Risk is measured against net executable liquidation value, not midpoint.
        # If a position loses a fresh/full exit quote, retain its last known exit
        # value for marking and freeze new entries until every position is observable.
        value=self.cash; uncertain=0
        for a,pos in self.pos.items():
            b=books.get(a); q=proceeds=0.
            if b and b.fresh(t,self.c.stale):
                q,proceeds,_=self.quote(a,b,'sell',qty=pos.qty)
                if q+EPS>=pos.qty:
                    self.last_exit_unit[a]=max(0.,proceeds/pos.qty)
                else:
                    uncertain+=1
            else:
                uncertain+=1
            cached=self.last_exit_unit.get(a,0.)
            value+=proceeds+max(0.,pos.qty-q)*cached if q>EPS else pos.qty*cached
        was_guarded=self.data_guard
        self.data_guard=uncertain>0
        self.risk_equity=value
        self.mark,_=self.market_equity(books,t)
        self.peak=max(self.peak,self.risk_equity)
        self.dd=max(self.dd,1-self.risk_equity/self.peak)
        if self.data_guard!=was_guarded:
            self.log(t,'data_guard_on' if self.data_guard else 'data_guard_off',
                     uncertain_positions=uncertain,risk_equity=self.risk_equity)
        if not self.halted and self.risk_equity<=self.c.bank*(1-self.c.loss_limit)+EPS:
            self.halted=True
            self.log(t,'risk_halt',equity=self.risk_equity,midpoint_equity=self.mark,data_guard=self.data_guard)
            # Submitted orders remain outstanding in this delayed FAK model.
    def position_budget(self,score,signal=None,market=None):
        c=self.c
        if c.sizing_mode=='percent': base=c.bank*c.stake_percent/100
        elif c.sizing_mode=='score': base=c.stake_min+(c.stake_max-c.stake_min)*max(0,min(1,score))
        else: base=c.stake
        # FDM de-risks each subsequent filled attempt; it never increases stake after a loss.
        if signal=='fdm' and market is not None:
            previous=self.fdm_last_budget.get(market)
            if previous is not None and previous>0:
                base=min(base,previous*c.fdm_attempt_decay)
        return base
    def enter(self,a,b,t,signal,score=0,priority=None,strength=0.):
        c=self.c; m=self.markets[a]
        if self.halted: self.entry_filters['halted']+=1; return
        if self.data_guard: self.entry_filters['data_guard']+=1; return
        if a in self.pos or a in self.pending: self.entry_filters['occupied']+=1; return
        if t<self.cool.get(a,0): self.entry_filters['cooldown']+=1; return
        if not b.fresh(t,c.stale) or b.mid() is None or not m.live: self.entry_filters['invalid_or_inactive']+=1; return
        if min(b.asks)-max(b.bids)>c.max_spread: self.entry_filters['spread']+=1; return
        if signal=='fdm':
            k=m.market
            if any(x.signal=='fdm' and self.markets[x.asset].market==k for x in self.pos.values()) or any(x.side=='buy' and x.reason=='fdm' and self.markets[x.asset].market==k for x in self.pending.values()): self.entry_filters['fdm_market_occupied']+=1; return
            if (c.fdm_attempts and self.fdm_entries[k]+sum(o.reason=='fdm' and self.markets[o.asset].market==k for o in self.pending.values() if o.side=='buy')>=c.fdm_attempts): self.entry_filters['fdm_attempt_cap']+=1; return
            if c.fdm_finish=='first' and k in self.fdm_won: self.entry_filters['fdm_first_profit']+=1; return
            if c.fdm_finish=='net' and self.fdm_pnl[k]>EPS: self.entry_filters['fdm_net_profit']+=1; return
        exposure=sum(p.cost for p in self.pos.values())+self.reserved()
        budget=min(self.position_budget(score,signal,m.market),self.cash-self.reserved(),c.bank*c.max_exposure-exposure,c.bank*c.max_event-self.event_cost(m.event))
        if priority is not None and priority<c.rank_high:
            # Reserve part of the existing exposure envelope; never expand it.
            lower_room=max(0,c.bank*c.max_exposure*(1-c.rank_reserve)-exposure)
            if lower_room+EPS<c.min_position and budget+EPS>=c.min_position:
                self.entry_filters['priority_reserve']+=1; return
            budget=min(budget,lower_room)
        if budget+EPS<c.min_position: self.entry_filters['budget']+=1; return
        price=min(b.asks); limit=min(.999,price+.01)
        q,cost,_=self.quote(a,b,'buy',budget=budget,limit=limit)
        if q<=EPS or q+EPS<m.min_size or cost<c.min_position: self.entry_filters['entry_depth_or_minimum']+=1; return
        exitq,exitvalue,_=self.quote(a,b,'sell',qty=q)
        if exitq+EPS<q: self.entry_filters['exit_depth']+=1; return
        # A binary share cannot pay more than $1 at resolution. Reject entries
        # whose all-in cost already exceeds the maximum net payout.
        max_upside=q*(1-c.slippage)/cost-1 if cost>0 else -1
        if max_upside<=0: self.entry_filters['no_upside']+=1; return
        # Reject entries whose immediate liquidation cost consumes the stop allowance.
        # Include the submitted limit as a worse-price sensitivity case.
        worst_unit=limit+fee(1,limit,m.fee_rate)+c.slippage
        friction=max(1-exitvalue/cost,1-(exitvalue/q)/worst_unit)
        if friction>=c.stop*c.entry_cost_guard:
            self.cost_guard_rejects+=1; self.entry_filters['friction']+=1; return
        self.entry_filters['submitted']+=1
        signal_mid=b.mid(); signal_spread=min(b.asks)-max(b.bids)
        self.pending[a]=Order(a,'buy',t,t+c.delay,budget,limit,signal,
                              float(score),float(strength),priority,signal_mid,signal_spread,m.fee_rate)
        self.log(t,'entry_request',asset=a,budget=budget,limit=limit,signal=signal,
                 score=round(float(score),6),strength=round(float(strength),6),
                 signal_mid=signal_mid,signal_spread=signal_spread,fee_rate=m.fee_rate,
                 bid_depth=b.depth('sell'),ask_depth=b.depth('buy'),
                 **({'priority':round(priority,6),'priority_tier':'high' if priority>=c.rank_high else 'regular'} if priority is not None else {}))
    def exit(self,a,t,reason):
        if a in self.pending: return
        if a not in self.exit_started:
            self.exit_started[a]=t; self.exit_requests+=1
        self.pending[a]=Order(a,'sell',t,t+self.c.delay,reason=reason)
        self.log(t,'exit_request',asset=a,reason=reason)
    def process(self,a,b,t):
        c=self.c; m=self.markets[a]; o=self.pending.get(a); p=self.pos.get(a)
        # Only a book update received at/after the modeled due time can execute.
        if o and t>=o.due:
            if o.side=='buy' and t-o.created>c.entry_ttl:
                self.pending.pop(a); self.uncertain_entries+=1; self.log(t,'entry_unobserved',asset=a); return
            if not b.fresh(t,c.stale): return
            if o.side=='buy':
                q,cost,f=self.quote(a,b,'buy',budget=min(o.budget,self.cash),limit=o.limit)
                self.pending.pop(a)
                if q<=EPS:
                    self.rejects+=1; self.log(t,'entry_unfilled',asset=a); self.cool[a]=t+c.cooldown; return
                spread=min(b.asks)-max(b.bids)
                exitq,exitvalue,_=self.quote(a,b,'sell',qty=q)
                # Revalidate the delayed order against the book that actually arrives.
                # If full exit depth is unavailable, preserve the simulated fill and
                # activate the data guard; a partial book is not a valid friction estimate.
                friction=None
                max_upside=q*(1-c.slippage)/cost-1 if cost>0 else -1
                if exitq+EPS>=q:
                    worst_unit=o.limit+fee(1,o.limit,m.fee_rate)+c.slippage
                    friction=max(1-exitvalue/cost,1-(exitvalue/q)/worst_unit)
                if max_upside<=0 or spread>c.max_spread or (friction is not None and friction>=c.stop*c.entry_cost_guard):
                    self.rejects+=1; self.entry_filters['execution_guard']+=1
                    self.log(t,'entry_execution_rejected',asset=a,spread=spread,friction=friction,
                             max_upside=max_upside,signal=o.reason,score=o.score,strength=o.strength,priority=o.priority)
                    self.cool[a]=t+c.cooldown; return
                q,cost,f=self.fill(a,b,'buy',budget=min(o.budget,self.cash),limit=o.limit)
                self.cash-=cost; self.fees+=f; self.commission+=f-q*c.slippage; self.slippage_cost+=q*c.slippage; self.turnover_buy+=cost-f; self.entries+=1; self.entry_lat.append(t-o.created); self.entry_lat=self.entry_lat[-10000:] if len(self.entry_lat)>10000 else self.entry_lat
                self.pos[a]=Position(a,q,cost,t,o.reason,o.score,o.strength,o.priority,o.signal_mid,o.signal_spread,o.fee_rate); self.position_pnl[a]=0.
                self.last_mid.pop(a,None)
                if b.mid() is not None: self.last_mid[a]=b.mid()
                if o.reason=='fdm':
                    self.fdm_entries[m.market]+=1
                    self.fdm_last_budget[m.market]=cost
                self.log(t,'entry_fill',asset=a,qty=q,cost=cost,expenses=f,latency=t-o.created,
                         signal=o.reason,score=o.score,strength=o.strength,priority=o.priority,
                         signal_mid=o.signal_mid,signal_spread=o.signal_spread,fill_mid=b.mid(),
                         fill_spread=spread,fee_rate=m.fee_rate,
                         max_upside=q*(1-c.slippage)/cost-1 if cost>0 else -1)
                if self.halted: self.exit(a,t,'risk_halt_after_fill')
                elif self.quote(a,b,'sell',qty=q)[0]+EPS<q: self.exit(a,t,'liquidity_loss_after_fill')
                return
            if p:
                q,proceeds,f=self.fill(a,b,'sell',qty=p.qty)
                if q>EPS:
                    cost=p.cost*q/p.qty; self.cash+=proceeds; self.realized+=proceeds-cost; self.position_pnl[a]+=proceeds-cost
                    self.closed_cost+=cost; self.closed_proceeds+=proceeds; self.fees+=f; self.commission+=f-q*c.slippage; self.slippage_cost+=q*c.slippage; self.turnover_sell+=proceeds+f
                    p.qty-=q; p.cost-=cost
                    self.log(t,'exit_fill',asset=a,qty=q,proceeds=proceeds,pnl=proceeds-cost,remaining=p.qty,expenses=f,
                             reason=o.reason,exit_mid=b.mid(),exit_spread=min(b.asks)-max(b.bids),
                             signal=p.signal,score=p.score,strength=p.strength,priority=p.priority)
                if p.qty<=EPS:
                    self.exits+=1; self.wins+=self.finish_cycle(a,p,t); self.close_lat.append(t-self.exit_started.pop(a)); self.close_lat=self.close_lat[-10000:] if len(self.close_lat)>10000 else self.close_lat; self.pos.pop(a); self.pending.pop(a); self.cool[a]=t+c.cooldown; self.last_market_close[m.market]=t; self.market_cycles[m.market]+=1; self.round_trips+=1; return
                if q>EPS: self.partial_exits+=1
                else: self.failed_exits+=1
                o.due=t+max(c.retry,c.delay); self.log(t,'exit_retry',asset=a,remaining=p.qty)
            return
        if p and not o:
            if not b.fresh(t,c.stale): return
            q,value,_=self.quote(a,b,'sell',qty=p.qty) if b.fresh(t,c.stale) else (0,0,0)
            r=value/p.cost-1 if p.cost else 0
            if self.halted: self.exit(a,t,'risk_halt')
            elif t-p.opened>=c.hold: self.exit(a,t,'timeout')
            elif q+EPS>=p.qty and r>=min(c.take,max(0.,(p.qty*(1-c.slippage)/p.cost-1)*c.take_upside_fraction)):
                target=min(c.take,max(0.,(p.qty*(1-c.slippage)/p.cost-1)*c.take_upside_fraction))
                if target>EPS:
                    self.log(t,'take_target_reached',asset=a,target=target,net_return=r,
                             maximum_theoretical_return=p.qty*(1-c.slippage)/p.cost-1)
                    self.exit(a,t,'take')
            elif q+EPS>=p.qty and r<=-c.stop: self.exit(a,t,'stop')
            elif q+EPS<p.qty: self.exit(a,t,'liquidity_loss')
    def finish_cycle(self,a,p,t):
        pnl=self.position_pnl.pop(a,0.)
        self.last_exit_unit.pop(a,None)
        self.log(t,'cycle_closed',asset=a,signal=p.signal,pnl=pnl,opened=p.opened,
                 holding_seconds=max(0.,t-p.opened),score=p.score,strength=p.strength,priority=p.priority)
        if p.signal=='fdm':
            k=self.markets[a].market; self.fdm_pnl[k]+=pnl
            if pnl>EPS: self.fdm_won.add(k)
        return pnl>EPS
    def settle(self,a,t,payout):
        order=self.pending.pop(a,None); p=self.pos.pop(a,None)
        if order and order.side=="buy":
            self.uncertain_entries+=1; self.log(t,"entry_unobserved_resolution",asset=a)
        if p:
            value=p.qty*payout; pnl=value-p.cost; self.cash+=value; self.realized+=pnl; self.exits+=1
            self.closed_cost+=p.cost; self.closed_proceeds+=value; self.position_pnl[a]=self.position_pnl.get(a,0)+pnl; self.wins+=self.finish_cycle(a,p,t)
            self.exit_started.pop(a,None); self.market_cycles[self.markets[a].market]+=1; self.settlements+=1; self.log(t,'settlement',asset=a,payout=payout,pnl=pnl)
    def scenario_exposure(self):
        groups=defaultdict(list)
        for a,m in self.markets.items(): groups[m.market].append(a)
        result={}
        for market,assets in groups.items():
            if not any(a in self.pos or a in self.pending for a in assets): continue
            held=[self.pos[a] for a in assets if a in self.pos]
            cost=sum(p.cost for p in held); reserved=sum(self.pending[a].budget for a in assets if a in self.pending and self.pending[a].side=='buy')
            payouts=[self.pos[a].qty if a in self.pos else 0 for a in assets]
            # Exact only for ordinary exhaustive binary outcomes at 0/1 settlement.
            result[market]={'open_cost':cost,'reserved_buy':reserved,'binary_settlement_pnl_min':min(payouts)-cost if len(assets)==2 else None,'binary_settlement_pnl_max':max(payouts)-cost if len(assets)==2 else None}
        return result
    def summary(self,books,t):
        def quant(xs,p): return sorted(xs)[math.ceil(len(xs)*p)-1] if xs else None
        return {'strategy':self.name,'cash':round(self.cash,4),'equity_conservative':round(self.equity(books,t),4),'equity_market':round(self.market_equity(books,t)[0],4),'unpriced_positions':self.market_equity(books,t)[1],'cost_guard_rejects':self.cost_guard_rejects,'entry_filters':dict(self.entry_filters),'fdm_attempts':dict(self.fdm_entries),'fdm_market_pnl':dict(self.fdm_pnl),'realized_pnl':round(self.realized,4),'expenses':round(self.fees,4),'commission':round(self.commission,4),'slippage_cost':round(self.slippage_cost,4),'buy_turnover':round(self.turnover_buy,4),'sell_turnover':round(self.turnover_sell,4),'market_cycles':dict(self.market_cycles),'binary_market_exposure':self.scenario_exposure(),'round_trips':self.round_trips,'settled_positions':self.settlements,'uncertain_entries':self.uncertain_entries,'entries':self.entries,'closed':self.exits,'wins':self.wins,'open_positions':len(self.pos),'pending':len(self.pending),'open_cost':round(sum(p.cost for p in self.pos.values()),4),'max_drawdown':round(self.dd,4),'risk_equity':round(self.risk_equity,4),'data_guard':self.data_guard,'liquidation_gap':round(self.mark-self.risk_equity,4),'halted':self.halted,'entry_rejects':self.rejects,'exit_requests':self.exit_requests,'partial_exit_attempts':self.partial_exits,'failed_exit_attempts':self.failed_exits,'entry_p95_s':quant(self.entry_lat,.95),'exit_p95_s':quant(self.close_lat,.95),'unclosed_exit_ages_s':[round(t-start,3) for start in self.exit_started.values()],'positions':[{'asset':a,'quantity':p.qty,'cost':p.cost,'opened':p.opened,'exit_pending':a in self.exit_started} for a,p in self.pos.items()],'orders':[asdict(o) for o in self.pending.values()],'accounting_error':round(self.cash+sum(p.cost for p in self.pos.values())-self.c.bank-self.realized,10)}

class Engine:
    """Each strategy sees the same tape with independent counterfactual capital/depth."""
    def __init__(self,markets,cfg,emit=lambda _:None,*,portfolio_mode='compare',policy=None,learner=None):
        if portfolio_mode not in ('shared','compare'): raise ValueError('Invalid portfolio mode')
        self.portfolio_mode=portfolio_mode; self.learner=learner
        self.markets={m.asset:m for m in markets}; self.cfg=cfg; self.books={}; self.hist=defaultdict(deque); self.emit=emit; self.t=0.; self.resolved=set(); self.timings=[]; self.resolution_winners={}; self.initial_mid={}; self.reference_favorite={}; self.market_assets=defaultdict(list); self.recovery_stats=defaultdict(int); self.rank_candidates={}; self.rank_deadline=None; self.rank_stats=defaultdict(int)
        for a,m in self.markets.items(): self.market_assets[m.market].append(a)
        self.portfolios=[Portfolio(n,cfg,self.markets,emit) for n in (RESEARCH_STRATEGIES if portfolio_mode=='compare' and policy and ('fdm' in [policy.get('strategy'),*policy.get('overrides',{}).values()]) else STRATEGIES if portfolio_mode=='compare' else ('shared',))]
        self.policy=validate_policy(policy or {},{m.event for m in self.markets.values()})
        self.subscribed=set(self.markets); self.entry_assets={a for a,m in self.markets.items() if m.live}; self.catalog_stats=defaultdict(int)
    def catalog_plan(self,candidates,limit,t):
        """Keep both outcomes, prioritise existing exposure, then discovery order."""
        groups={}
        for m in candidates:
            if m.market not in self.resolution_winners and m.live:
                groups.setdefault(m.market,[]).append(m)
        pairs={k:v for k,v in groups.items() if len(v)==2 and len({m.asset for m in v})==2}
        pinned={self.markets[a].market for p in self.portfolios for a in (*p.pos,*p.pending)}
        if self.learner is not None: pinned.update(k for k in self.learner.pending if k in self.market_assets)
        selected={}; eligible=set()
        for k in sorted(pinned):
            for a in self.market_assets[k]: selected[a]=self.markets[a]
        for k,pair in pairs.items():
            extra=sum(m.asset not in selected for m in pair)
            if len(selected)+extra>limit: continue
            for m in pair: selected[m.asset]=m; eligible.add(m.asset)
        return {'type':'catalog','t':t,'markets':[asdict(m) for m in selected.values()],'eligible':sorted(eligible)}
    def apply_catalog(self,r):
        t=r['t']; new={m.asset:m for m in (Market(**x) for x in r['markets'])}
        active=set(new); eligible=set(r['eligible']) & active
        protected={a for p in self.portfolios for a in (*p.pos,*p.pending)}
        if not protected<=active: raise ValueError('Catalog would drop exposure')
        added=active-self.subscribed; removed=self.subscribed-active; disabled=self.entry_assets-eligible
        for a,m in new.items():
            old=self.markets.get(a)
            if old and (old.market,old.event,old.outcome)!=(m.market,m.event,m.outcome): raise ValueError('Conflicting market identity')
            if a not in self.market_assets[m.market]: self.market_assets[m.market].append(a)
            self.markets[a]=m
        for key in list(self.rank_candidates):
            if key[1] not in eligible: self.rank_candidates.pop(key); self.rank_stats['discarded']+=1
        for a in disabled|removed:
            self.hist.pop(a,None)
            for p in self.portfolios:
                o=p.pending.get(a)
                if o and o.side=='buy':
                    p.pending.pop(a); p.uncertain_entries+=1; p.log(t,'entry_unobserved_catalog',asset=a)
        for a in removed:
            self.books.pop(a,None)
            if self.learner is not None: self.learner.forget_market(self.markets[a].market)
            for p in self.portfolios:
                p.last_depth.pop(a,None); p.last_mid.pop(a,None); p.last_exit_unit.pop(a,None)
                if not p.depth_used.get(a):
                    p.depth_used.pop(a,None); p.depth_high.pop(a,None)
                # Preserve simulated consumed liquidity and per-market cycle history on re-entry.
        self.subscribed=active; self.entry_assets=eligible
        self.catalog_stats['refreshes']+=1; self.catalog_stats['added_tokens']+=len(added); self.catalog_stats['removed_tokens']+=len(removed)
        self.emit({'type':'catalog_refresh','t':t,'added':len(added),'removed':len(removed),'active':len(active),'eligible':len(eligible),'retained':len(active-eligible),'added_markets':[asdict(new[a]) for a in sorted(added)],'removed_assets':sorted(removed)})
    def scan_error(self,r):
        self.catalog_stats['errors']+=1; self.emit(r)
    def selected(self,event):
        if self.policy['events'] is not None and event not in self.policy['events']: return ()
        name=self.policy['overrides'].get(event,self.policy['strategy'])
        return STRATEGIES if name=='all' else (name,)
    def set_policy(self,policy):
        new=validate_policy(policy,{m.event for m in self.markets.values()})
        old={m.event:self.selected(m.event) for m in self.markets.values()}
        if self.portfolio_mode=='compare' and 'fdm' in [new['strategy'],*new['overrides'].values()] and not any(p.name=='fdm' for p in self.portfolios):
            raise ValueError('FDM requires selection before comparative session starts')
        self.policy=new
        self.clear_ranking()
        for a,m in self.markets.items():
            if old[m.event]!=self.selected(m.event): self.hist[a].clear()
    def invalidate(self,t):
        if not math.isfinite(t) or t<self.t: return
        self.t=t; self.books.clear(); self.hist.clear(); self.clear_ranking()
        if self.learner is not None: self.learner.gap()
        # Abandon unexecuted entries on data gap; keep all positions/exits.
        for p in self.portfolios:
            p.last_depth.clear()
            for a,o in list(p.pending.items()):
                if o.side=='buy':
                    del p.pending[a]; p.uncertain_entries+=1; p.log(t,'entry_unobserved_gap',asset=a)
            p.log(t,'feed_gap')
        self.tick(t)
    def clear_ranking(self):
        self.rank_stats['discarded']+=len(self.rank_candidates)
        self.rank_candidates.clear(); self.rank_deadline=None
    def offer(self,p,a,t,name,size_score,strength):
        # One latest observation per asset/portfolio, never a queue of duplicate ticks.
        k=(p.name,a); prev=self.rank_candidates.get(k)
        if prev is None or strength>prev[3]:
            self.rank_candidates[k]=(t,name,size_score,strength)
        if self.rank_deadline is None: self.rank_deadline=t+self.cfg.rank_window
    def priority(self,p,a,b,size_score,strength,signal=None):
        # Heuristic quality index, not an expected return or calibrated probability.
        c=self.cfg; m=self.markets[a]
        target=min(p.position_budget(size_score,signal,m.market),c.bank*c.max_event,c.bank*c.max_exposure)
        if target<=EPS or not b.asks or not b.bids: return None
        q,cost,_=p.quote(a,b,'buy',budget=target,limit=min(.999,min(b.asks)+.01))
        if q<=EPS or cost<c.min_position or q+EPS<m.min_size: return None
        exitq,value,_=p.quote(a,b,'sell',qty=q)
        if exitq+EPS<q: return None
        friction=max(0,1-value/cost)
        headroom=max(0,1-friction/max(EPS,c.stop*c.entry_cost_guard))
        coverage=min(1,cost/target)
        return .65*max(0,min(1,strength))+.25*headroom+.10*coverage
    def flush_ranking(self,t):
        if self.rank_deadline is None or t+EPS<self.rank_deadline: return
        candidates=self.rank_candidates; self.rank_candidates={}; self.rank_deadline=None
        self.rank_stats['batches']+=1; ranked=[]; c=self.cfg
        portfolios={p.name:p for p in self.portfolios}
        for (pn,a),(observed,name,size_score,strength) in candidates.items():
            p=portfolios[pn]; b=self.books.get(a)
            if (a not in self.entry_assets or a in self.resolved or name not in self.selected(self.markets[a].event) or
                not b or not b.fresh(t,c.stale) or t-observed>min(c.stale,max(1.,2*c.rank_window)) or
                observed<=p.last_market_close.get(self.markets[a].market,-math.inf) or p.halted):
                self.rank_stats['expired']+=1; continue
            priority=self.priority(p,a,b,size_score,strength,name)
            if priority is None:
                self.rank_stats['unrankable']+=1; continue
            ranked.append((priority,pn,a,name,size_score,strength))
        self.rank_stats['ranked']+=len(ranked)
        for priority,pn,a,name,size_score,strength in sorted(ranked,key=lambda x:(-x[0],x[1],x[2],x[3])):
            p=portfolios[pn]; b=self.books[a]; before=p.entry_filters['submitted']
            p.log(t,'signal_candidate',asset=a,signal=name,score=round(size_score,6),
                  strength=round(strength,6),priority=round(priority,6),
                  priority_tier='high' if priority>=c.rank_high else 'regular',mid=b.mid(),
                  spread=min(b.asks)-max(b.bids),bid_depth=b.depth('sell'),
                  ask_depth=b.depth('buy'),fee_rate=self.markets[a].fee_rate)
            p.enter(a,b,t,name,score=size_score,priority=priority,strength=strength)
            if p.entry_filters['submitted']>before:
                self.rank_stats['submitted']+=1
                self.rank_stats['high_submitted' if priority>=c.rank_high else 'regular_submitted']+=1
    def tick(self,t,dispatch=True):
        if not math.isfinite(t): return
        self.t=max(t,self.t)
        for p in self.portfolios:
            p.risk(self.books,self.t)
            for a,pos in list(p.pos.items()):
                if p.halted or self.t-pos.opened>=self.cfg.hold: p.exit(a,self.t,'risk_or_timeout')
            for a,o in list(p.pending.items()):
                if o.side=='buy' and self.t-o.created>self.cfg.entry_ttl:
                    del p.pending[a]; p.uncertain_entries+=1; p.log(self.t,'entry_unobserved',asset=a)
        if dispatch and self.cfg.rank_window: self.flush_ranking(self.t)
    def update(self,a,b,t):
        if a not in self.subscribed or a in self.resolved or not math.isfinite(t) or t<self.t: return
        start=time.perf_counter_ns(); c=self.cfg
        # Finish the prior observation window before ingesting a later update.
        if c.rank_window and self.rank_deadline is not None and t>self.rank_deadline+EPS: self.tick(t)
        self.t=t; self.books[a]=b
        if self.learner is not None and self.learner.enabled:
            market=self.markets[a].market
            observed=self.learner.observe(market,self.market_assets[market],self.markets,self.books,t,c.stale)
            if observed is not None: self.emit({'type':'learning_observation','t':t,**observed})
        h=self.hist[a]; mid=b.mid()
        if c.rank_window:
            for p in self.portfolios: self.rank_candidates.pop((p.name,a),None)
        if mid is not None and b.fresh(t,c.stale):
            self.initial_mid.setdefault(a,mid)
            k=self.markets[a].market; pair=self.market_assets[k]
            if k not in self.reference_favorite and len(pair)==2:
                other=next(x for x in pair if x!=a); ob=self.books.get(other)
                if ob and ob.fresh(t,c.stale) and ob.mid() is not None and abs(b.t-ob.t)<=1 and abs(mid-ob.mid())>EPS:
                    self.reference_favorite[k]=a if mid>ob.mid() else other
            if h and t-h[-1][0]>c.stale: h.clear()
            if h and math.floor(t*10)==math.floor(h[-1][0]*10): h[-1]=(t,mid)
            else: h.append((t,mid))
            while len(h)>10000: h.popleft()
            while h and h[0][0]<t-c.lookback: h.popleft()
        else: h.clear()
        for p in self.portfolios: p.refresh_depth(a,b)
        self.tick(t,dispatch=False)
        for p in self.portfolios: p.process(a,b,t); p.risk(self.books,t)
        # Require time coverage, not merely a burst of same-second messages.
        if a in self.entry_assets and mid is not None and h and len(h)>=3 and t-h[0][0]>=c.lookback*.5 and b.fresh(t,c.stale):
            bd=b.depth('sell'); ad=b.depth('buy'); imb=(bd-ad)/(bd+ad) if bd+ad else 0
            for p in self.portfolios:
                # Re-entry must use fresh observations after the previous completed cycle.
                obs=[(ts,v) for ts,v in h if ts>p.last_market_close.get(self.markets[a].market,-math.inf)]
                if len(obs)<3 or t-obs[0][0]<c.lookback*.5: continue
                change=mid-obs[0][1]
                # Time-weighted mean, not message-frequency-weighted mean.
                elapsed=obs[-1][0]-obs[0][0]
                avg=sum((v+obs[i+1][1])*.5*(obs[i+1][0]-ts) for i,(ts,v) in enumerate(obs[:-1]))/elapsed
                signals={'momentum':change>=c.min_signal,'reversal':avg-mid>=c.min_signal,'imbalance':imb>.65 and change>c.min_signal*.4}
                # Experimental, causal price-recovery feature; not a trained probability.
                eligible=self.selected(self.markets[a].event)
                drop=0.
                if 'fdm' in eligible and p.name in ('fdm','shared'):
                    peak=max(v for _,v in obs[:-1]); low=min(v for _,v in obs[:-1]); drop=peak-low; bounce=mid-low
                    fav=self.reference_favorite.get(self.markets[a].market)
                    side_ok=c.fdm_side=='both' or (fav is not None and ((c.fdm_side=='favorite' and a==fav) or (c.fdm_side=='underdog' and a!=fav)))
                    signals['fdm']=side_ok and drop>=c.min_signal and 0<bounce<=drop*.65 and bounce>=c.min_signal*.15 and obs[-2][1]<mid and next(i for i,(_,v) in enumerate(obs[:-1]) if v==peak)<max(i for i,(_,v) in enumerate(obs[:-1]) if v==low)
                    if c.fdm_model!='legacy':
                        pair=self.market_assets[self.markets[a].market]; other=next((x for x in pair if x!=a),None); ob=self.books.get(other)
                        other_mid=ob.mid() if len(pair)==2 and ob and ob.fresh(t,c.stale) and abs(b.t-ob.t)<=1 else None
                        f=recovery_features(obs,max(b.bids),min(b.asks),bd,ad,other_mid,self.markets[a].fee_rate,c.slippage,c.min_signal,c.delay)
                        decision=recovery_evaluate(f,c.fdm_model); self.recovery_stats['evaluations']+=1
                        signals['fdm']=bool(side_ok and decision and decision['eligible'])
                        if signals['fdm']: self.recovery_stats['eligible']+=1
                    else: decision=None
                else: signals['fdm']=False; decision=None
                scores={'momentum':change,'reversal':avg-mid,'imbalance':max(0,change)*max(0,imb),'fdm':drop}
                for name in eligible:
                    if (p.name=='shared' or p.name==name) and signals[name]:
                        size_score=decision['score'] if name=='fdm' and decision else max(0,min(1,(scores[name]-c.min_signal)/(2*c.min_signal)))
                        strength=(decision['score'] if name=='fdm' and decision else
                                  .5*max(0,imb)+.5*min(1,max(0,change)/(2*c.min_signal)) if name=='imbalance' else
                                  min(1,max(0,scores[name])/(2*c.min_signal)))
                        if not c.rank_window:
                            p.enter(a,b,t,name,score=size_score,strength=strength); break
                        if a in p.pos or a in p.pending or p.halted or p.data_guard or t<p.cool.get(a,0): continue
                        self.offer(p,a,t,name,size_score,strength)
        self.timings.append((time.perf_counter_ns()-start)/1e6)
        if len(self.timings)>10000: self.timings=self.timings[-5000:]
    def resolve(self,market,winner,t):
        # Reject malformed or backwards local tape timestamps.
        if not math.isfinite(t) or t<self.t: return
        # Ignore unresolved/ambiguous results instead of inventing a payout.
        assets=[a for a,m in self.markets.items() if m.market==market]
        if market in self.resolution_winners:
            if self.resolution_winners[market]!=winner: self.emit({'type':'conflicting_resolution','t':t,'market':market})
            return
        if winner not in assets: self.emit({'type':'ambiguous_resolution','t':t,'market':market}); return
        self.resolution_winners[market]=winner
        if self.learner is not None:
            learned=self.learner.resolve(market,winner,assets,t)
            if learned.get('status') not in ('disabled',):
                self.emit({'type':'learning_update','t':t,**learned})
        for key in list(self.rank_candidates):
            if key[1] in assets: self.rank_candidates.pop(key); self.rank_stats['discarded']+=1
        for a in assets:
            self.resolved.add(a)
            for p in self.portfolios: p.settle(a,t,float(a==winner))
        self.tick(t)
    def report(self):
        ts=sorted(self.timings)
        return {'mode':'PAPER_ONLY','fdm_model':self.cfg.fdm_model,'recovery_stats':dict(self.recovery_stats),'ranking':{'window_s':self.cfg.rank_window,'reserve_fraction':self.cfg.rank_reserve,'high_threshold':self.cfg.rank_high,'queued':len(self.rank_candidates),**self.rank_stats},'portfolio_mode':self.portfolio_mode,'policy':self.policy,'markets':len(self.subscribed),'unique_markets':len({self.markets[a].market for a in self.subscribed}),'catalog':{'observed_events':len({m.event for m in self.markets.values()}),'observed_markets':len(self.market_assets),'observed_tokens':len(self.markets),'eligible_tokens':len(self.entry_assets-self.resolved),'retained_tokens':len(self.subscribed-self.entry_assets),**self.catalog_stats},'last_time':self.t,'processing_ms_p95':ts[math.ceil(.95*len(ts))-1] if ts else None,'learning':self.learner.report() if self.learner is not None else {'enabled':False,'status':'not_attached'},'strategies':[p.summary(self.books,self.t) for p in self.portfolios]}
