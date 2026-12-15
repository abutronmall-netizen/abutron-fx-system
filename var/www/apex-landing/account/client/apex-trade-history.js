/* ABUTRON client portal: Trade history. Real broker data for the signed-in client's own IC Markets, JustMarkets and Ultima Markets accounts only.
   GET /account/api/client/trade-history (read-only). All text goes in through textContent. Accounts are masked by the server. */
(function(){
"use strict";
var TZ="Africa/Johannesburg",PAGE=50,root=null,state={data:null,err:null,filter:{}},busy=false,timer=null;
function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!==undefined&&x!==null)e.textContent=String(x);return e}
function isNum(v){return typeof v==="number"&&isFinite(v)}
function px(v){return isNum(v)?v.toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:5}):"\u2013"}
function vol(v){return isNum(v)?v.toFixed(2):"\u2013"}
function money(v,cur){if(!isNum(v))return "\u2013";var s=Math.abs(v).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});var sign=v<0?"\u2212":"";return cur==="USD"||!cur?sign+"$"+s:sign+s+" "+cur}
function pnl(v,cur){if(!isNum(v))return "\u2013";return (v>0?"+":"")+money(v,cur)}
function when(iso){if(!iso)return "\u2013";var d=new Date(iso);if(isNaN(+d))return "\u2013";return d.toLocaleString("en-GB",{timeZone:TZ,day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"})}
function whenY(iso){if(!iso)return "\u2013";var d=new Date(iso);if(isNaN(+d))return "\u2013";return d.toLocaleString("en-GB",{timeZone:TZ,day:"2-digit",month:"short",year:"numeric",hour:"2-digit",minute:"2-digit"})}
function chip(text,cls){return el("span","abx-th-chip "+cls,text)}
function sideChip(s){return chip(s==="BUY"?"Buy":s==="SELL"?"Sell":"\u2013",s==="BUY"?"buy":s==="SELL"?"sell":"muted")}
function cell(tr,label,node,cls){var td=el("td",cls||"");td.setAttribute("data-label",label);if(node instanceof Node)td.append(node);else td.textContent=node;tr.append(td);return td}
function table(heads,numCols){var w=el("div","abx-th-wrap"),t=el("table","abx-th-table"),h=el("thead"),r=el("tr");heads.forEach(function(x,i){var th=el("th",numCols.indexOf(i)>=0?"num":"",x);r.append(th)});h.append(r);t.append(h);var b=el("tbody");t.append(b);w.append(t);return {wrap:w,body:b}}
function empty(text){return el("p","abx-th-empty",text)}
function unavailable(title,text){var b=el("div","abx-th-unavailable");b.append(el("strong","",title),el("span","",text));return b}
function tile(label,value,cls){var t=el("div","abx-th-tile");t.append(el("span","",label),el("b",cls||"",value));return t}

function positions(a){
 var s=el("div","abx-th-block");s.append(el("h4","","Open positions"));
 if(!a.positions.length){s.append(empty("No open positions."));return s}
 var t=table(["Opened","Symbol","Side","Volume","Entry","Stop","Target","Floating P&L"],[3,4,5,6,7]);
 a.positions.forEach(function(p){var tr=el("tr");cell(tr,"Opened",when(p.opened_at_utc));cell(tr,"Symbol",el("strong","",p.symbol||"\u2013"));cell(tr,"Side",sideChip(p.side));cell(tr,"Volume",vol(p.volume),"num");cell(tr,"Entry",px(p.open_price),"num");cell(tr,"Stop",px(p.stop_loss),"num");cell(tr,"Target",px(p.take_profit),"num");cell(tr,"Floating P&L",pnl(p.floating_pnl,a.currency),"num "+(p.floating_pnl>0?"pos":p.floating_pnl<0?"neg":""));t.body.append(tr)});
 s.append(t.wrap);return s}
function pending(a){
 var s=el("div","abx-th-block");s.append(el("h4","","Pending orders"));
 if(a.pending_orders.length){
  var t=table(["Symbol","Type","Volume","Price","Stop","Target"],[2,3,4,5]);
  a.pending_orders.forEach(function(o){var tr=el("tr");cell(tr,"Symbol",el("strong","",o.symbol||"\u2013"));cell(tr,"Type",o.order_type||"\u2013");cell(tr,"Volume",vol(o.volume),"num");cell(tr,"Price",px(o.price),"num");cell(tr,"Stop",px(o.stop_loss),"num");cell(tr,"Target",px(o.take_profit),"num");t.body.append(tr)});
  s.append(t.wrap)}
 else if(a.pending_count>0&&!a.pending_detail_available)s.append(empty(a.pending_count+" pending order"+(a.pending_count===1?"":"s")+" on this account. "+(a.pending_note||"Details are not available.")));
 else s.append(empty("No pending orders."));
 return s}
function deals(a,key){
 var s=el("div","abx-th-block");s.append(el("h4","","Deals \u00b7 last 90 days"));
 if(!a.deals_available){s.append(unavailable("Closed trades are not available for this account",a.deals_note||"The broker link does not export closed deals for this account."));return s}
 if(!a.deals.length){s.append(empty("Your broker shows no deals in the last 90 days."));return s}
 var f=state.filter[key]||(state.filter[key]={q:"",kind:"all",n:PAGE});
 var bar=el("div","abx-th-filters"),q=el("input","abx-th-input");q.type="search";q.placeholder="Filter by symbol";q.value=f.q;q.setAttribute("aria-label","Filter deals by symbol");
 var k=el("select","abx-th-input");[["all","All deals"],["Close","Closed only"],["Open","Opened only"]].forEach(function(o){var op=el("option","",o[1]);op.value=o[0];if(f.kind===o[0])op.selected=true;k.append(op)});k.setAttribute("aria-label","Filter by deal type");
 bar.append(q,k);s.append(bar);
 var host=el("div");s.append(host);
 function draw(){
  host.replaceChildren();
  var rows=a.deals.filter(function(d){return (!f.q||String(d.symbol||"").toLowerCase().indexOf(f.q.toLowerCase())>=0)&&(f.kind==="all"||d.action===f.kind)});
  if(!rows.length){host.append(empty("No deals match this filter."));return}
  var t=table(["Time","Symbol","Side","Deal","Volume","Price","Profit","Costs","Net"],[4,5,6,7,8]);
  rows.slice(0,f.n).forEach(function(d){var tr=el("tr");cell(tr,"Time",whenY(d.time_utc));cell(tr,"Symbol",el("strong","",d.symbol||"\u2013"));cell(tr,"Side",sideChip(d.side));cell(tr,"Deal",chip(d.action||"\u2013",d.action==="Close"?"closed":"open"));cell(tr,"Volume",vol(d.volume),"num");cell(tr,"Price",px(d.price),"num");
   cell(tr,"Profit",d.action==="Close"?pnl(d.profit,a.currency):"\u2013","num "+(d.action==="Close"&&d.profit>0?"pos":d.action==="Close"&&d.profit<0?"neg":""));cell(tr,"Costs",isNum(d.costs)&&d.costs!==0?pnl(d.costs,a.currency):"\u2013","num");
   cell(tr,"Net",d.action==="Close"?pnl(d.net,a.currency):"\u2013","num "+(d.action==="Close"&&d.net>0?"pos":d.action==="Close"&&d.net<0?"neg":""));t.body.append(tr)});
  host.append(t.wrap);
  var foot=el("div","abx-th-foot");foot.append(el("span","","Showing "+Math.min(f.n,rows.length)+" of "+rows.length+" deals"));
  if(rows.length>f.n){var m=el("button","abx-th-more","Show more");m.type="button";m.addEventListener("click",function(){f.n+=PAGE;draw()});foot.append(m)}
  host.append(foot)}
 q.addEventListener("input",function(){f.q=q.value.trim();f.n=PAGE;draw()});
 k.addEventListener("change",function(){f.kind=k.value;f.n=PAGE;draw()});
 draw();return s}
function confirmations(a){
 var s=el("div","abx-th-block");s.append(el("h4","","Broker order confirmations \u00b7 last 90 days"));
 if(!a.confirmations_available){return null}
 if(!a.confirmations.length){s.append(empty("No orders have been confirmed by the broker in the last 90 days."));return s}
 var t=table(["Time","Symbol","Side","Type","Volume","Price","Stop","Target","Status","Source"],[4,5,6,7]);
 a.confirmations.forEach(function(c){var tr=el("tr");cell(tr,"Time",whenY(c.time_utc));cell(tr,"Symbol",el("strong","",c.symbol||"\u2013"));cell(tr,"Side",sideChip(c.side));cell(tr,"Type",c.order_type||"\u2013");cell(tr,"Volume",vol(c.volume),"num");cell(tr,"Price",px(c.price),"num");cell(tr,"Stop",px(c.stop_loss),"num");cell(tr,"Target",px(c.take_profit),"num");cell(tr,"Status",chip(c.status||"\u2013",c.status==="Rejected"?"sell":"open"));cell(tr,"Source",c.source||"\u2013");t.body.append(tr)});
 s.append(t.wrap);return s}
function account(a,i){
 var sec=el("article","abx-th-account panel"),head=el("header","abx-th-head"),left=el("div"),right=el("div","abx-th-chips");
 left.append(el("h3","",a.broker+" \u00b7 "+(a.environment==="LIVE"?"Live":"Demo")),el("p","abx-th-sub","Account "+a.account_masked));
 right.append(chip(a.environment==="LIVE"?"Live account":"Demo account",a.environment==="LIVE"?"live":"demo"));
 if(!a.available)right.append(chip("Data unavailable","muted"));else if(a.stale)right.append(chip("Delayed data","warn"));else right.append(chip("Live data","buy"));
 head.append(left,right);sec.append(head);
 if(!a.available){sec.append(unavailable("Trade data is unavailable for this account",a.reason||"The broker data feed for this account is not reachable right now. Nothing is estimated."));return sec}
 var tiles=el("div","abx-th-tiles");
 tiles.append(tile("Balance",money(a.balance,a.currency)),tile("Equity",money(a.equity,a.currency)),tile("Open positions",String(a.positions.length)),tile("Pending orders",a.pending_count===null?"\u2013":String(a.pending_count)));
 sec.append(tiles,el("p","abx-th-updated","Broker data updated "+whenY(a.source_synced_at_utc)+" SAST"+(a.currency==="USC"?" \u00b7 cent account, amounts in USC":"")));
 sec.append(positions(a),pending(a),deals(a,a.account_masked+a.broker));
 var c=confirmations(a);if(c)sec.append(c);
 return sec}
function render(){
 if(!root)return;
 root.replaceChildren();
 var head=el("div","abx-th-title");head.append(el("span","eyebrow","TRADE HISTORY"),el("h2","","Your positions, orders and deals"),el("p","","Live data from your IC Markets, JustMarkets and Ultima Markets accounts only. Amounts are in each account's own currency and times are SAST. Account numbers are masked."));
 root.append(head);
 if(state.err&&!state.data){root.append(unavailable("Trade history is temporarily unavailable","The portal could not reach the broker data service. No trades are assumed. Try again in a minute."));return}
 var accts=(state.data&&state.data.accounts)||[];
 if(!accts.length){root.append(unavailable("No IC Markets, JustMarkets or Ultima Markets account is linked","Link an account under Trading accounts. Your positions, pending orders and deals will appear here once it is connected."));return}
 accts.forEach(function(a,i){root.append(account(a,i))})}
function load(){
 if(busy)return;busy=true;
 fetch("/account/api/client/trade-history",{credentials:"same-origin",cache:"no-store"}).then(function(r){
  if(r.status===401){state.err="signed-out";return null}
  if(r.status===403){state.err="verify";return null}
  if(!r.ok){state.err="http";return null}
  return r.json()}).then(function(d){if(d){state.data=d;state.err=null}render()}).catch(function(){state.err="net";render()}).then(function(){busy=false});
}
function visible(){var v=document.getElementById("apex-view-trades");return v&&!v.hidden}
function init(){
 var v=document.getElementById("apex-view-trades");if(!v)return false;
 v.querySelectorAll(".apex-placeholder").forEach(function(n){n.remove()});
 root=el("div","abx-th-root");v.append(root);render();
 new MutationObserver(function(){if(visible())load()}).observe(v,{attributes:true,attributeFilter:["hidden"]});
 if(visible())load();
 timer=setInterval(function(){if(!document.hidden&&visible())load()},60000);
 return true}
if(!init()){var mo=new MutationObserver(function(){if(init())mo.disconnect()});mo.observe(document.documentElement,{childList:true,subtree:true})}
})();
