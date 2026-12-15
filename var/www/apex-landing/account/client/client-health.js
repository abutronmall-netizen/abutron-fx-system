/* ABUTRON client portal: account health panel, recent trades card and mobile table labels.
   Read-only. Data comes only from the signed-in client's own owner-scoped APIs. */
(() => {
 "use strict";
 const portal=document.getElementById("portalSection");
 if(!portal)return;
 const views={dashboard:document.getElementById("apex-view-dashboard"),
  accounts:document.getElementById("apex-view-accounts")};
 const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined&&text!==null)n.textContent=String(text);return n;};
 const sast=s=>{const x=new Date(s);return Number.isFinite(x.getTime())?
  x.toLocaleString("en-ZA",{timeZone:"Africa/Johannesburg",dateStyle:"short",timeStyle:"short"})+" SAST":"—";};
 const hm=s=>{const x=new Date(s);return Number.isFinite(x.getTime())?
  x.toLocaleTimeString("en-ZA",{timeZone:"Africa/Johannesburg",hour:"2-digit",minute:"2-digit"}):"—";};
 const age=sec=>{if(typeof sec!=="number"||!Number.isFinite(sec))return "No recent price";
  if(sec<90)return sec+" s ago";if(sec<5400)return Math.round(sec/60)+" min ago";
  if(sec<172800)return Math.round(sec/3600)+" h ago";return Math.round(sec/86400)+" days ago";};
 const usd=x=>typeof x==="number"&&Number.isFinite(x)?(x<0?"−$":"$")+Math.abs(x).toFixed(2):"—";
 const tone={CONNECTED_TRADING_OFF:"warn",SWITCH_PENDING:"warn",NOT_CONNECTED:"bad",ENGINE_STALE:"warn",
  PRICES_STALE:"warn",CONNECTED_NO_ENGINE:"warn",RISK_PAUSED:"warn",SAFETY_CHECK:"warn",ENGINE_BLOCKED:"warn",TRADING_ON_WAITING:"ok",TRADING_ON:"ok"};

 function makePanel(where){
  if(!where)return null;
  const box=el("section","panel abx-health");
  box.setAttribute("aria-live","polite");
  box.append(el("span","eyebrow","ACCOUNT HEALTH"),el("h2","","Your trading accounts right now"),
   el("p","abx-health-note","Checking your accounts…"));
  const list=el("div","abx-health-list");box.append(list);
  box.append(el("p","abx-health-foot","Reasons are plain-language summaries from the trading engine for your own accounts. Exact strategy settings are not shown. Read-only: nothing here changes your trading switch."));
  if(where.firstChild)where.insertBefore(box,where.firstChild.nextSibling);else where.append(box);
  return box;
 }
 const panels=[makePanel(views.dashboard),makePanel(views.accounts)].filter(Boolean);

 function kv(grid,k,v,cls){const d=el("div","abx-kv");d.append(el("span","",k),el("strong",cls||"",v));grid.append(d);}
 function card(a){
  const c=el("article","abx-acct");
  const head=el("div","abx-acct-head");
  head.append(el("strong","",a.broker+" · "+a.environment+" · "+a.account_masked),
   el("span","abx-pill abx-"+(tone[a.state]||"warn"),a.state_label));
  c.append(head);
  const grid=el("div","abx-grid");
  kv(grid,"Connection",a.connection_status==="CONNECTED"?"Connected":"Not connected",a.connection_status==="CONNECTED"?"abx-okt":"abx-badt");
  kv(grid,"Trading switch",a.trading_switch==="ON"?"ON":"OFF"+(a.trading_switch_reason==="RISK_CHECK"?" (paused by risk check)":a.trading_switch_reason==="SAFETY_CHECK"?" (waiting for safety check)":a.trading_switch_pending?" (change pending)":""),a.trading_switch==="ON"?"abx-okt":"abx-warnt");
  kv(grid,"Last price update",a.quote?age(a.quote.last_quote_age_seconds):(a.environment==="DEMO"&&a.broker==="FP Markets"?"No recent price":"Not tracked for this account"));
  kv(grid,"Broker data synced",a.broker_history_synced_at_utc?sast(a.broker_history_synced_at_utc):"—");
  c.append(grid,el("p","abx-explain",a.explanation));
  const e=a.engine;
  if(e&&Array.isArray(e.blocked_reasons)&&e.blocked_reasons.length&&a.trading_switch==="ON"){
   c.append(el("h3","","Why recent trades didn't open (last "+(e.window_minutes||60)+" min)"));
   const ul=el("ul","abx-reasons");
   for(const r of e.blocked_reasons){const li=el("li");li.append(el("span","",r.label),
    el("small",""," "+r.count+" check"+(r.count===1?"":"s")+" · latest "+hm(r.last_at_utc)));ul.append(li);}
   c.append(ul);
   if(Array.isArray(e.recent_blocked)&&e.recent_blocked.length){
    const rl=el("ul","abx-recent");
    for(const r of e.recent_blocked){rl.append(el("li","",hm(r.at_utc)+" · "+r.symbol+" · "+r.label));}
    const det=el("details","abx-details");det.append(el("summary","","Latest skipped setups"),rl);c.append(det);
   }
  }else if(e&&a.trading_switch==="ON"&&e.engine_fresh&&e.blocked_known!==false){
   c.append(el("p","abx-explain","No skipped setups in the last hour."));
  }
  return c;
 }
 function renderHealth(d,msg){
  for(const p of panels){
   const note=p.querySelector(".abx-health-note"),list=p.querySelector(".abx-health-list");
   list.replaceChildren();
   if(!d){note.textContent=msg;continue;}
   const accts=Array.isArray(d.accounts)?d.accounts:[];
   if(!accts.length){note.textContent="No broker accounts are linked yet. Add one under Trading accounts.";continue;}
   note.textContent="Updated "+sast(d.checked_at_utc)+". Refreshes every 30 seconds.";
   for(const a of accts)list.append(card(a));
  }
 }

 /* Dashboard "RECENT TRADES" card: real broker deals from the owner-scoped native history. */
 function infoCard(title){
  for(const c of document.querySelectorAll(".apex-info-card")){
   const o=c.querySelector(".apex-overline");if(o&&o.textContent.trim()===title)return c;}
  return null;
 }
 function renderRecent(h){
  const card=infoCard("RECENT TRADES"),bal=infoCard("BALANCE & EQUITY");
  if(!card)return;
  const p=card.querySelector("p");let list=card.querySelector(".abx-recent-trades");
  if(!list){list=el("ul","abx-recent-trades");card.append(list);}
  list.replaceChildren();
  const all=h&&Array.isArray(h.accounts)?h.accounts:null;
  const accts=all?all.filter(a=>a&&a.available===true):[];
  if(!all){if(p)p.textContent="Broker trade history is temporarily unavailable. No trades are assumed.";return;}
  if(!all.length){if(p)p.textContent="No IC Markets or JustMarkets account is linked yet.";return;}
  if(!accts.length){if(p)p.textContent="Broker trade data is not available for your accounts right now. No trades are assumed.";return;}
  const closes=[];
  for(const a of accts)for(const x of a.deals||[])if(x&&x.action==="Close")closes.push(Object.assign({acct:a.account_masked,cur:a.currency},x));
  closes.sort((x,y)=>String(y.time_utc).localeCompare(String(x.time_utc)));
  const top=closes.slice(0,5),someOff=accts.some(a=>a.deals_available!==true),someOn=accts.some(a=>a.deals_available===true);
  if(p)p.textContent=top.length?"Last closed trades (from your broker). Full history under Trade history.":
   (someOn?"Your broker shows no closed trades in the last 90 days.":"Closed-trade history is not available for your accounts yet.")+(someOn&&someOff?" Closed trades for JustMarkets are not available yet.":"");
  for(const x of top){
   const li=el("li");const m=typeof x.net==="number"?x.net:x.profit;
   li.append(el("span","",sast(x.time_utc)+" · "+x.symbol+" · "+x.acct),el("strong",m>=0?"abx-okt":"abx-badt",(x.cur==="USD"||!x.cur)?usd(m):(m>=0?"+":"−")+Math.abs(m).toFixed(2)+" "+x.cur));
   list.append(li);
  }
  if(bal){const bp=bal.querySelector("p");if(bp)bp.textContent=accts.map(a=>a.account_masked+": balance "+((a.currency==="USD"||!a.currency)?usd(a.balance):a.balance.toFixed(2)+" "+a.currency)+" · equity "+((a.currency==="USD"||!a.currency)?usd(a.equity):a.equity.toFixed(2)+" "+a.currency)+" · open "+(a.positions||[]).length).join("  |  ");}
 }

 /* Mobile: label each table cell with its column heading so tables collapse into cards. */
 function labelTables(){
  for(const t of document.querySelectorAll("table.apex-fp-table")){
   const heads=[...t.querySelectorAll("thead th")].map(th=>th.textContent.trim());
   t.classList.add("abx-cards");
   for(const tr of t.querySelectorAll("tbody tr")){
    const tds=tr.children;
    if(tds.length===1){tds[0].setAttribute("data-label","");continue;}
    for(let i=0;i<tds.length;i++)if(!tds[i].hasAttribute("data-label"))tds[i].setAttribute("data-label",heads[i]||"");
   }
  }
 }
 let pend=false;
 new MutationObserver(()=>{if(pend)return;pend=true;requestAnimationFrame(()=>{pend=false;labelTables();});})
  .observe(portal,{childList:true,subtree:true});

 let busy=false;
 async function refresh(){
  if(portal.hidden||document.hidden||busy)return;busy=true;
  try{
   const [r1,r2]=await Promise.all([
    fetch("/account/api/client/account-health",{credentials:"same-origin",cache:"no-store"}),
    fetch("/account/api/client/trade-history",{credentials:"same-origin",cache:"no-store"})]);
   if(r1.status===401){renderHealth(null,"Sign in to view your accounts.");return;}
   if(r1.status===403){renderHealth(null,"Verify your email to view account health.");}
   else renderHealth(r1.ok?await r1.json():null,"Account health is temporarily unavailable.");
   renderRecent(r2.ok?await r2.json():null);
  }catch(_){renderHealth(null,"Account health is temporarily unavailable.");}
  finally{busy=false;labelTables();}
 }
 new MutationObserver(()=>{if(!portal.hidden)void refresh();}).observe(portal,{attributes:true,attributeFilter:["hidden"]});
 document.addEventListener("visibilitychange",()=>{if(!document.hidden)void refresh();});
 if(!portal.hidden)void refresh();
 setInterval(()=>void refresh(),30000);
})();
