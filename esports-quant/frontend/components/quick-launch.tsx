"use client";
import {useEffect,useState} from "react";
import {Card,CardHeader,CardTitle,CardDescription,CardContent} from "@/components/ui/card";
import {Button} from "@/components/ui/button";
import {Input} from "@/components/ui/input";

type Config=Record<string,number|string>;
type Sizing="fixed"|"score"|"percent";
type Model="legacy"|"low"|"balanced"|"high";
type Quick={bank:string;stake:string;stakeMin:string;stakeMax:string;percent:string;spread:string;sizing:Sizing;mode:"live"|"demo";portfolio:"shared"|"compare";seconds:string;fdm:boolean;model:Model};
type Saved={config?:Config;mode?:string;portfolio_mode?:string;seconds?:number;duration_version?:number;limit?:number;seed?:number;tracking?:string;games?:string[];kinds?:string[];policy?:{strategy?:string}};
const games=["CS2","LoL","Dota 2","Valorant","Football","Basketball","Tennis","Hockey"];
const storageKey="quant-settings-v2";
const models:Model[]=["legacy","low","balanced","high"];
const readSaved=():Saved=>{try{return JSON.parse(localStorage.getItem(storageKey)||"{}")||{}}catch{return {}}};
const initial=(d:Config,s:Saved):Quick=>{
 const c={...d,...s.config};
 return {bank:String(c.bank),stake:String(c.stake),stakeMin:String(c.stake_min),stakeMax:String(c.stake_max),percent:String(c.stake_percent),spread:String(Number((Number(c.max_spread)*100).toFixed(6))),
 sizing:c.sizing_mode==="score"||c.sizing_mode==="percent"?c.sizing_mode:"fixed",mode:s.mode==="demo"?"demo":"live",portfolio:s.portfolio_mode==="compare"?"compare":"shared",seconds:String(s.duration_version===3?(s.seconds??1200):(s.seconds==null||s.seconds===300?1200:s.seconds)),fdm:s.policy?.strategy==="fdm",model:models.includes(c.fdm_model as Model)?c.fdm_model as Model:"legacy"};
};
const selectClass="h-9 w-full min-w-0 rounded-lg border border-input bg-background px-2 text-sm focus-visible:outline-ring disabled:opacity-50";
export function QuickLaunch({active,onStarted}:{active:boolean;onStarted:(s:unknown)=>void}){
 const [defaults,setDefaults]=useState<Config|null>(null),[q,setQ]=useState<Quick|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
 useEffect(()=>{let alive=true;(async()=>{try{const r=await fetch("/api/config",{cache:"no-store"});if(!r.ok)throw Error("HTTP "+r.status);const d:Config=await r.json();if(alive){setDefaults(d);setQ(initial(d,readSaved()));}}catch(e){if(alive)setError(String(e));}})();return()=>{alive=false}},[]);
 const put=<K extends keyof Quick>(key:K,value:Quick[K])=>setQ(old=>old?{...old,[key]:value}:old);
 const locked=active||busy;
 async function start(){
  if(!q||!defaults||locked)return;
  setBusy(true);setError("");
  try{
   const positive=(raw:string,label:string)=>{const n=Number(raw);if(!raw.trim()||!Number.isFinite(n)||n<=0)throw Error(label+": укажите число больше нуля.");return n;};
   const bank=positive(q.bank,"Рабочий банк"),spread=positive(q.spread,"Максимальный спред")/100,seconds=positive(q.seconds,"Длительность");
   if(spread>=1)throw Error("Максимальный спред должен быть меньше 100 центов.");
   if(!Number.isInteger(seconds)||seconds>(q.mode==="demo"?3600:172800))throw Error("Допустимая длительность: Demo до 3600 с, Live до 172800 с.");
   const low=q.sizing==="score"?positive(q.stakeMin,"Минимум позиции"):q.sizing==="percent"?bank*positive(q.percent,"Доля банка")/100:positive(q.stake,"Размер позиции");
   const high=q.sizing==="score"?positive(q.stakeMax,"Максимум позиции"):low;
   if(low>high||high>bank)throw Error("Размер позиции: 0 < минимум ≤ максимум ≤ банк.");
   const saved=readSaved(),c:Config={...defaults,bank,stake:high,sizing_mode:q.sizing,stake_min:q.sizing==="score"?low:Math.min(1,bank),stake_max:q.sizing==="score"?high:Math.min(10,bank),stake_percent:q.sizing==="percent"?Number(q.percent):1,max_spread:spread,min_position:Math.min(Number(defaults.min_position),low),fdm_model:q.model};
   const chosen=Array.isArray(saved.games)?games.filter(g=>saved.games!.includes(g)):games;
   if(!chosen.length)throw Error("Выберите дисциплины в расширенных настройках.");
   const payload={config:c,mode:q.mode,seconds,portfolio_mode:q.portfolio,seed:42,limit:saved.limit??120,tracking:saved.tracking==="full"?"full":"compact",games:chosen,kinds:["map","match"],policy:{strategy:q.fdm?"fdm":"all",events:null,overrides:{}}};
   const r=await fetch("/api/start",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
   const data=await r.json();if(!r.ok)throw Error(data.error||"HTTP "+r.status);
   onStarted(data);
   try{localStorage.setItem(storageKey,JSON.stringify({...payload,duration_version:3}))}catch{}
  }catch(e){setError(e instanceof Error?e.message:String(e));}finally{setBusy(false);}
 }
 return <Card className="quant-quick-launch shrink-0 min-w-0 shadow-none dark:ring-0" id="quick-launch">
  <CardHeader><div className="flex flex-wrap items-start justify-between gap-3"><div className="min-w-0"><CardTitle>Быстрый запуск</CardTitle><CardDescription>Настройки виртуального банка и стратегии перед началом сессии</CardDescription></div>
  {q&&<div className="flex min-w-0 max-w-full flex-wrap items-center gap-3"><label className="flex items-center gap-2 text-sm"><input aria-label="FDM эксперимент" type="checkbox" className="size-4 accent-primary" checked={q.fdm} disabled={locked} onChange={e=>put("fdm",e.target.checked)}/>FDM эксперимент</label><select aria-label="Модель FDM" className={selectClass+" quant-model-select"} disabled={locked||!q.fdm} value={q.model} onChange={e=>put("model",e.target.value as Model)}><option value="legacy">Базовый</option><option value="low">Low Risk</option><option value="balanced">Balanced</option><option value="high">High Risk</option></select></div>}</div></CardHeader>
  <CardContent>{!q?<p className="text-sm text-muted-foreground">Загрузка настроек…</p>:<form onSubmit={e=>{e.preventDefault();void start()}}>
  <fieldset disabled={locked} className="quant-quick-fields grid min-w-0 gap-3">
  <label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Рабочий банк, $<Input aria-label="Рабочий банк, $" type="number" min="0.01" step="any" value={q.bank} onChange={e=>put("bank",e.target.value)}/></label>
  <label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Размер позиции<select aria-label="Размер позиции" className={selectClass} value={q.sizing} onChange={e=>put("sizing",e.target.value as Sizing)}><option value="fixed">Фиксированный $</option><option value="score">Диапазон по сигналу</option><option value="percent">% от банка</option></select></label>
  {q.sizing==="score"?<div className="quant-range-fields grid min-w-0 grid-cols-2 gap-2"><label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Мин. $<Input aria-label="Минимум позиции, $" type="number" step="any" min="0.01" value={q.stakeMin} onChange={e=>put("stakeMin",e.target.value)}/></label><label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Макс. $<Input aria-label="Максимум позиции, $" type="number" step="any" min="0.01" value={q.stakeMax} onChange={e=>put("stakeMax",e.target.value)}/></label></div>:q.sizing==="percent"?<label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Доля банка, %<Input aria-label="Доля банка, %" type="number" step="any" min="0.01" max="100" value={q.percent} onChange={e=>put("percent",e.target.value)}/></label>:<label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Сумма позиции, $<Input aria-label="Сумма позиции, $" type="number" step="any" min="0.01" value={q.stake} onChange={e=>put("stake",e.target.value)}/></label>}
  <label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Макс. спред, ¢<Input aria-label="Макс. спред, ¢" type="number" min="0.01" max="99.99" step="any" value={q.spread} onChange={e=>put("spread",e.target.value)}/></label>
  <label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Режим торговли<select aria-label="Режим торговли" className={selectClass} value={q.mode} onChange={e=>{const mode=e.target.value as Quick["mode"];setQ(old=>old?{...old,mode,seconds:mode==="demo"&&Number(old.seconds)>3600?"3600":old.seconds}:old)}}><option value="live">Live · виртуально</option><option value="demo">Demo</option></select></label>
  <label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Учёт банка<select aria-label="Учёт банка" className={selectClass} value={q.portfolio} onChange={e=>put("portfolio",e.target.value as Quick["portfolio"])}><option value="shared">Общий банк</option><option value="compare">Сравнение</option></select></label>
  <label className="grid min-w-0 content-start gap-1 text-xs text-muted-foreground">Длительность, с<Input aria-label="Длительность, с" type="number" min="1" max={q.mode==="demo"?3600:172800} step="1" value={q.seconds} onChange={e=>put("seconds",e.target.value)}/></label>
  </fieldset><div className="quant-quick-actions mt-3 flex flex-wrap items-center gap-2">{[1200,3600,21600,86400,172800].filter(v=>q.mode==="live"||v<=3600).map(v=><Button key={v} variant={Number(q.seconds)===v?"secondary":"outline"} size="sm" type="button" disabled={locked} onClick={()=>put("seconds",String(v))}>{v===1200?"20 мин":`${v/3600} ч`}</Button>)}<span className="flex-1"/><Button asChild size="sm" variant="ghost"><a href="#/launch">Настроить / Авто</a></Button><Button type="submit" size="sm" disabled={locked}>{busy?"Запуск…":"Авто · запуск"}</Button></div>
  <p className="mt-2 text-xs text-muted-foreground">{q.fdm?"FDM включён: только экспериментальная стратегия вместо трёх базовых. Модель не обучена.":"FDM выключен: Momentum, Reversal и Imbalance."} {q.portfolio==="compare"?"Банк на каждый портфель; при FDM остальные портфели не торгуют.":"Один общий банк."} {active?"Параметры применяются при следующем запуске.":"Стандартные параметры движка; дисциплины и лимит из сохранённых настроек."}</p>
  </form>}{error&&<p role="alert" className="mt-2 text-sm text-destructive">{error}</p>}</CardContent>
 </Card>;
}
