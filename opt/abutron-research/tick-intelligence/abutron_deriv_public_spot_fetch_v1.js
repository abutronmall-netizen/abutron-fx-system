#!/usr/bin/node
'use strict';
/* ABUTRON Deriv official public spot history collector, no auth and no orders.
   Only WebSocket methods active_symbols and ticks_history are ever sent.
   Deriv public spot price is NOT live MT5 bid/ask or a broker-fill attestation. */
const fs=require('fs'),path=require('path'),WebSocket=require('/usr/share/nodejs/ws');
const CFG='/opt/abutron-research/tick-intelligence/public_spot_calibration_v1.json';
const cfg=JSON.parse(fs.readFileSync(CFG,'utf8'));
if(cfg.schema!=='abutron.deriv.public_spot_research_calibration.v1'||
   cfg.crossvalidated_official_public_deriv_spot_vs_native_mt5!==true||
   cfg.live_order_or_model_promotion_authority!==false||
   Object.keys(cfg.symbols||{}).sort().join(',')!==['R_10','R_100','R_25','R_50','R_75'].sort().join(',')){
 throw new Error('PUBLIC_SPOT_FROZEN_CALIBRATION_UNTRUSTED');
}
const STATE=process.env.STATE_DIRECTORY||'/var/lib/abutron-public-spot-research';
if(!fs.statSync(STATE).isDirectory())throw Error('UNSAFE_PUBLIC_SPOT_STATE_DIRECTORY');
const realState=fs.realpathSync(STATE);
if(STATE!=='/var/lib/abutron-public-spot-research'||![
 '/var/lib/abutron-public-spot-research',
 '/var/lib/private/abutron-public-spot-research'].includes(realState))
 throw Error('UNSAFE_PUBLIC_SPOT_STATE_TARGET');
const OUTPUT=path.join(STATE,'latest-batch.json');
const last=path.join(STATE,'latest-report.json');
let prior=null;
if(fs.existsSync(last)&&!fs.lstatSync(last).isSymbolicLink()){
 try{prior=JSON.parse(fs.readFileSync(last,'utf8'))}catch(e){prior=null}
}
const now=Math.floor(Date.now()/1000);
const recent=prior&&prior.schema==='abutron.deriv.public_spot_storage.v1'&&
 prior.last_api_quote_epoch>now-2100;
const PAGES_LIMIT=recent?1:6;
const startFloor=now-(recent?2700:15000);
const SYMBOLS=['R_10','R_25','R_50','R_75','R_100'];
const pool=Object.fromEntries(SYMBOLS.map(s=>[s,{quotes:new Map(),pages:0}]));
const pending=new Map();
let reqid=2000,finished=false;
const socket=new WebSocket('wss://api.derivws.com/trading/v1/options/ws/public',{handshakeTimeout:8000});
const timeout=setTimeout(()=>fatal('DERIV_PUBLIC_SPOT_HISTORY_DEADLINE_EXCEEDED'),35000);
function fatal(msg){
 if(finished)return;
 finished=true;clearTimeout(timeout);
 console.error('ABUTRON_PUBLIC_SPOT_FETCH_FAILED',String(msg).slice(0,180));
 try{socket.terminate()}catch(e){}
 process.exitCode=2;
}
function request(symbol,end){
 if(!SYMBOLS.includes(symbol))return fatal('PUBLIC_SYMBOL_OUTSIDE_ALLOWLIST');
 const id=++reqid;
 pending.set(id,{symbol,end});
 socket.send(JSON.stringify({ticks_history:symbol,style:'ticks',count:1000,end,req_id:id}));
}
function done(){
 if(finished)return;
 finished=true;clearTimeout(timeout);
 try{
  let total=0,latest=0;
  const groups={};
  for(const symbol of SYMBOLS){
   const p=pool[symbol];
   const quotes=[...p.quotes].sort((a,b)=>a[0]-b[0]);
   if(quotes.length<500)throw Error('PUBLIC_HISTORY_TOO_FEW_QUOTE_TICKS_'+symbol);
   const first=quotes[0][0],end=quotes.at(-1)[0];
   if(end<now-150||end>now+10)throw Error('LATEST_PUBLIC_SPOT_QUOTE_STALE_OR_FUTURE_'+symbol);
   if(first<now-40000)throw Error('PUBLIC_HISTORY_TOO_OLD');
   latest=Math.max(latest,end);total+=quotes.length;
   groups[symbol]={ticks:quotes,pages:p.pages,earliest_epoch:first,latest_epoch:end};
  }
  const payload={schema:'abutron.deriv.public_spot_batch.v1',sampled_utc:new Date().toISOString(),
   source_url:'wss://api.derivws.com/trading/v1/options/ws/public',
   api_methods_requested:['active_symbols','ticks_history'],
   api_authenticated:false,portfolio_or_trade_methods_called:false,
   official_symbol_identity_verified:true,
   quote_type:'PUBLIC_DERIV_SPOT_NOT_MT5_LIVE_EXECUTABLE_BID_ASK',
   calibrated_quote_basis_available:true,all_mt5_symbol_matches_historical_only:true,
   tick_count:total,symbol_count:SYMBOLS.length,batch_quote_latest_epoch:latest,
   requested_history_pages_per_symbol_max:PAGES_LIMIT,
   groups};
  const temp=path.join(STATE,'.public-spot-'+process.pid+'.tmp');
  if(fs.existsSync(temp))throw Error('PUBLIC_BATCH_TEMP_EXISTS');
  const fd=fs.openSync(temp,'wx',0o600);
  fs.writeSync(fd,JSON.stringify(payload)+'\n');
  fs.fsyncSync(fd);fs.closeSync(fd);
  if(fs.existsSync(OUTPUT)&&fs.lstatSync(OUTPUT).isSymbolicLink())throw Error('PUBLIC_SPOT_BATCH_SYMLINK');
  fs.renameSync(temp,OUTPUT);
  console.log('DERIV_PUBLIC_SPOT_HISTORY_CAPTURED','ticks',total,'symbols',SYMBOLS.length,
    'pages_per_symbol',PAGES_LIMIT,'last_quote_age_sec',now-latest,
    'account_auth',false,'orders',0);
  socket.close();
 }catch(e){fatal(e.message)}
}
socket.on('open',()=>socket.send(JSON.stringify({active_symbols:'brief',req_id:1999})));
socket.on('message',buf=>{
 if(finished)return;
 let response;
 try{response=JSON.parse(buf.toString('utf8'))}catch(e){fatal('PUBLIC_RESPONSE_JSON_INVALID');return}
 if(response.error){fatal('API_'+String(response.error.code));return}
 if(response.req_id===1999){
  if(!Array.isArray(response.active_symbols))return fatal('OFFICIAL_ACTIVE_SYMBOLS_INVALID');
  for(const symbol of SYMBOLS){
   const spec=cfg.symbols[symbol];
   const match=response.active_symbols.find(x=>x.underlying_symbol===symbol &&
       x.market==='synthetic_index' &&
       x.underlying_symbol_name===spec.mt5_symbol.replace('.0',''));
   if(!match)return fatal('DERIV_OFFICIAL_PUBLIC_SYMBOL_IDENTITY_INVALID_'+symbol);
  }
  for(const symbol of SYMBOLS)request(symbol,'latest');
  return;
 }
 if(pending.has(response.req_id)){
  const ask=pending.get(response.req_id);pending.delete(response.req_id);
  const symbol=ask.symbol,history=response.history;
  if(!history||!Array.isArray(history.times)||!Array.isArray(history.prices)||
     history.times.length!==history.prices.length||history.times.length<20||
     history.times.length>1000)return fatal('BAD_HISTORY_ARRAY_'+symbol);
  const bucket=pool[symbol];bucket.pages++;
  let previous=0;
  for(let i=0;i<history.times.length;i++){
   const epoch=history.times[i],quote=history.prices[i];
   if(!Number.isInteger(epoch)||epoch<now-40000||epoch>now+10||
      !Number.isFinite(Number(quote))||Number(quote)<=0||
      epoch<=previous)return fatal('TICK_ROW_INVALID_TIMESTAMP_OR_PRICE_'+symbol);
   previous=epoch;
   if(bucket.quotes.has(epoch)&&bucket.quotes.get(epoch)!==Number(quote))
    return fatal('DERIV_PUBLIC_TICK_TIMESTAMP_PRICE_CONFLICT_'+symbol);
   bucket.quotes.set(epoch,Number(quote));
  }
  const earliest=history.times[0];
  if(bucket.pages<PAGES_LIMIT&&earliest>startFloor+30)
   request(symbol,String(earliest-1));
  if(pending.size===0&&SYMBOLS.every(s=>pool[s].pages>0&&
          (pool[s].pages>=PAGES_LIMIT||Math.min(...pool[s].quotes.keys())<=startFloor+30)))
    done();
 }
});
socket.on('error',e=>fatal('WEBSOCKET_'+e.message));
socket.on('close',()=>{if(!finished)fatal('WEBSOCKET_CLOSED_EARLY')});
