"""Bounded disk recording for paper sessions; never feeds sampled data into the engine."""
import csv, json, os, time
from pathlib import Path

MODES=('compact','full')
EVENT_LIMIT=32*1024**2
TAPE_LIMIT=256*1024**2
INTERVAL=60
FIELDS=('t','elapsed_s','strategy','cash','equity_market','equity_conservative','risk_equity','data_guard','liquidation_gap','realized_pnl','expenses','commission','slippage_cost','entries','closed','wins','open_positions','pending','max_drawdown','unpriced_positions','halted','entry_rejects','book_updates','feed_gaps','observed_events','observed_markets','eligible_tokens','retained_tokens','refreshes','added_tokens','removed_tokens','errors')

def atomic_report(path, report):
    p=Path(path); tmp=p.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8') as f:
        json.dump(report,f,ensure_ascii=False,allow_nan=False,indent=2)
        f.flush(); os.fsync(f.fileno())
    os.replace(tmp,p)

class BoundedLog:
    def __init__(self,path,limit):
        self.f=Path(path).open('wb'); self.limit=limit; self.size=0; self.omitted=0; self.capped=False
    def write(self,row):
        if self.capped:
            self.omitted+=1; return
        raw=(json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode('utf-8')
        if self.size+len(raw)>self.limit:
            self.capped=True; self.omitted+=1; return
        self.f.write(raw); self.size+=len(raw)
    def flush(self): self.f.flush()
    def close(self): self.f.close()

class Tracker:
    def __init__(self,path,mode,meta,*,event_limit=EVENT_LIMIT,tape_limit=TAPE_LIMIT):
        if mode not in MODES: raise ValueError('Invalid tracking mode')
        self.path=Path(path); self.mode=mode; self.events=BoundedLog(self.path/'events.jsonl',event_limit)
        self.tape=BoundedLog(self.path/'tape.jsonl',tape_limit) if mode=='full' else None
        self.csvfile=(self.path/'timeline.csv').open('w',encoding='utf-8',newline='')
        self.csv=csv.DictWriter(self.csvfile,fieldnames=FIELDS); self.csv.writeheader()
        self.started=time.time(); self.last_t=None; self.last_wall=None; self.snapshots=0; self.records=0
        self.meta=meta; atomic_report(self.path/'session.json',{'tracking_mode':mode,'started_at':self.started,**meta})
        if self.tape: self.tape.write(meta)
    def record(self,row):
        self.records+=1
        if self.tape: self.tape.write(row)
    def event(self,row): self.events.write(row)
    def status(self):
        return {'mode':self.mode,'records':self.records,'snapshots':self.snapshots,'event_bytes':self.events.size,'events_omitted':self.events.omitted,'tape_bytes':self.tape.size if self.tape else 0,'tape_omitted':self.tape.omitted if self.tape else 0,'tape_complete':False if not self.tape else not self.tape.capped,'timeline_bytes':self.csvfile.tell() if not self.csvfile.closed else (self.path/'timeline.csv').stat().st_size}
    def due(self,t,now): return self.last_t is None or t-self.last_t>=INTERVAL or now-self.last_wall>=INTERVAL
    def checkpoint(self,report,elapsed,counts,status,*,force=False):
        now=time.monotonic(); t=report.get('last_time',0)
        if not force and not self.due(t,now): return
        if self.last_t!=t or self.last_wall is None or now-self.last_wall>=INTERVAL:
            for p in report.get('strategies',[]):
                self.csv.writerow({k:({'t':t,'elapsed_s':round(elapsed,2),**p,**counts,**report.get('catalog',{})}).get(k,'') for k in FIELDS})
            self.snapshots+=1
        self.last_t=t; self.last_wall=now
        self.events.flush(); self.csvfile.flush()
        if self.tape: self.tape.flush()
        atomic_report(self.path/'report.json',{**report,**counts,'source':self.meta['source'],'config':self.meta['config'],'run_id':self.path.name,'status':status,'elapsed':elapsed,'started_at':self.started,'tracking':self.status()})
    def close(self):
        self.events.close(); self.csvfile.close()
        if self.tape: self.tape.close()
