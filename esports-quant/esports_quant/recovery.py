"""Causal, untrained FDM feature/scenario laboratory (paper only).
Scores are dimensionless evidence indices, NOT probabilities or expected returns.
"""
import math

PROFILES={
    'low': (0.67, .20, .04, .65, .70),
    'balanced': (.56, .35, .065, .85, .85),
    'high': (.46, .55, .10, 1., 1.),
}

def clip(v): return max(0.,min(1.,v))

def features(obs, bid, ask, bd, ad, other_mid, fee_rate, slippage, min_signal, delay):
    if len(obs)<3 or not 0<bid<ask<1 or bd<=0 or ad<=0: return None
    t,mid=obs[-1]; elapsed=t-obs[0][0]
    if elapsed<=0: return None
    # Peak MUST precede trough, and trough precedes the final observation.
    peak=obs[0][1]; peak_i=0; best=(0.,0,0)
    for i,(_,v) in enumerate(obs[:-1]):
        if v>peak: peak,peak_i=v,i
        if peak-v>best[0]: best=(peak-v,peak_i,i)
    drop,pi,li=best
    if drop<=0: return None
    low=obs[li][1]; bounce=mid-low
    changes=[obs[i][1]-obs[i-1][1] for i in range(1,len(obs))]
    variation=sum(abs(x) for x in changes)
    vol=math.sqrt(sum(x*x for x in changes)/elapsed)
    spread=ask-bid
    imbalance=(bd-ad)/(bd+ad)
    friction=ask-bid+fee_rate*(ask*(1-ask)+bid*(1-bid))+2*slippage
    # Scenario scores are intentionally independent of future data and outcome.
    return {'drop':drop,'bounce':bounce,'bounce_fraction':bounce/drop,
            'drop_seconds':obs[li][0]-obs[pi][0], 'recovery_seconds':t-obs[li][0],
            'volatility':vol,'path_efficiency':abs(mid-obs[0][1])/max(variation,1e-12),
            'imbalance':imbalance,'spread':spread,'relative_spread':spread/mid,
            'friction':friction,'depth_balance':min(bd,ad)/max(bd,ad),
            'complement_error':None if other_mid is None else abs(mid+other_mid-1),
            'last_change':changes[-1], 'latency_move':vol*math.sqrt(max(0,delay)),
            'signal_scale':min_signal}

def evaluate(f, profile):
    if f is None: return None
    threshold,max_rel_spread,max_complement,max_execution,max_noise=PROFILES[profile]
    d=f['drop']; bounce=f['bounce']; scale=f['signal_scale']; r=f['bounce_fraction']
    # Four distinct competing hypotheses: recovery, trend continuation, noise,
    # and adverse execution. These are scores; they need not sum to one.
    speed=clip((max(0,bounce)/max(f['recovery_seconds'],1e-9))/(d/max(f['drop_seconds'],1e-9)))
    recovery=(.20*clip(d/(2*scale))+.20*clip(bounce/max(d*.4,1e-12))+
              .14*clip((f['imbalance']+1)/2)+.10*f['depth_balance']+
              .12*clip(1-f['friction']/max(d,1e-12))+.14*clip(1-f['latency_move']/max(d,1e-12))+.10*speed)
    continuation=clip(.5*(1-clip(r))+.3*clip(-f['imbalance'])+.2*f['path_efficiency'])
    noise=clip(.5*(1-f['path_efficiency'])+.5*clip(f['latency_move']/max(d,1e-12)))
    execution=clip((f['friction']+f['latency_move'])/max(d,1e-12))
    eligible=(d>=scale and 0<r<=.80 and f['last_change']>0 and
              f['relative_spread']<=max_rel_spread and f['complement_error'] is not None and
              f['complement_error']<=max_complement and recovery>=threshold and recovery>continuation and execution<=max_execution and noise<=max_noise)
    return {'eligible':eligible,'score':recovery,'continuation':continuation,'noise':noise,'execution':execution}
