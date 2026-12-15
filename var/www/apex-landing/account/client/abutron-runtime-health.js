/* ABUTRON execution & signal health, read only; no order or account writes. */
"use strict";
(() => {
  const apex=location.pathname.startsWith("/apex/");
  const admin=!apex && !!document.getElementById("adminPanel");
  const host=apex ? document.querySelector(".workspace main") :
     document.getElementById(admin?"tab-overview":"portalSection");
  if(!host)return;
  const card=document.createElement("section");
  card.className="abutron-runtime-health";
  card.setAttribute("aria-label","Execution and signal health");
  const head=document.createElement("div");head.className="arh-head";
  const h=document.createElement("h2");h.textContent="Execution & signal health";
  const timestamp=document.createElement("span");timestamp.className="arh-clock";timestamp.textContent="Checking…";
  head.append(h,timestamp);
  const grid=document.createElement("div");grid.className="arh-grid";
  const fields={};
  const cards=admin||apex?[["runners","Trading runners · IC Markets & JustMarkets"],["signals","Research OS · qualified signals"],["risk","Risk & reconciliation"]]
                         :[["runners","Your trading accounts"],["signals","Research OS"],["risk","Risk"]];
  for(const [key,label] of cards){
    const item=document.createElement("article");item.className="arh-item";
    const title=document.createElement("span");title.className="arh-label";title.textContent=label;
    const value=document.createElement("strong");value.className="arh-value";value.textContent="Checking";
    const detail=document.createElement("small");detail.className="arh-detail";detail.textContent="";
    fields[key]={item,value,detail};item.append(title,value,detail);grid.append(item);
  }
  const note=document.createElement("p");note.className="arh-note";
  note.textContent="Read-only monitoring from the live runners, broker position export and Research OS. Nothing on this card can place, change or close a trade.";
  card.append(head,grid,note);
  if(apex){
    const marker=host.querySelector("#safetyNotice");if(marker)marker.after(card);else host.prepend(card);
  }else if(admin){
    const marker=host.querySelector(".page-heading");if(marker)marker.after(card);else host.prepend(card);
  }else{
    const marker=host.querySelector(".account-top");if(marker)marker.after(card);else host.prepend(card);
  }
  const STATES=["OK","WARNING","DOWN","UNKNOWN"];
  const LABEL={OK:"Healthy",WARNING:"Attention",DOWN:"Unavailable",UNKNOWN:"Unknown"};
  const mk=(tag,cls,text)=>{const x=document.createElement(tag);if(cls)x.className=cls;if(text!=null)x.textContent=String(text);return x;};
  const pill=(state,code)=>{const s=STATES.includes(String(state))?String(state):"UNKNOWN";const x=mk("span","abx-pill abx-pill-"+s.toLowerCase(),LABEL[s]);if(code)x.title=code;return x;};
  const show=(key,state,value,lines)=>{const f=fields[key];
    f.value.replaceChildren(pill(state),mk("span","arh-value-text",value));
    const list=(Array.isArray(lines)?lines:[lines]).filter(Boolean);f.detail.replaceChildren();
    const rows=list.filter(x=>typeof x==="object"),text=list.filter(x=>typeof x!=="object");
    for(const t of text)f.detail.append(mk("p","arh-line",t));
    if(rows.length){const ul=mk("ul","arh-rows");for(const r of rows){const li=mk("li","arh-row");const top=mk("div","arh-row-top");
      top.append(mk("span","arh-row-name",r.name));if(r.state)top.append(pill(r.state,r.code));li.append(top);
      if(r.sub)li.append(mk("span","arh-row-sub",r.sub));
      for(const w of (r.why||[])){const y=mk("span","arh-row-why",w.text);if(w.code)y.title="Technical code: "+w.code;li.append(y);}
      ul.append(li);}f.detail.append(ul);}
    for(const s of STATES)f.item.classList.remove("arh-"+s.toLowerCase());
    if(state)f.item.classList.add("arh-"+String(state).toLowerCase());};
  const ago=(s)=>{if(s==null||!isFinite(s))return "age unknown";s=Math.max(0,Math.round(s));
    return s<90?s+"s ago":s<5400?Math.round(s/60)+" min ago":Math.round(s/3600)+" h ago";};
  const sast=(stamp)=>{const v=Date.parse(stamp||"");
    return Number.isFinite(v)?new Date(v).toLocaleTimeString("en-ZA",{timeZone:"Africa/Johannesburg",hour12:false,hour:"2-digit",minute:"2-digit"})+" SAST":"–";};
  const worst=(list)=>list.includes("DOWN")?"DOWN":list.includes("WARNING")?"WARNING":list.length?"OK":"UNKNOWN";
  const CODES={IC_OWNER_RISK_UNRECONCILED:"risk guard holding — open risk not reconciled",IC_RUNNER_NOT_OK:"runner not ready",
    IC_SWITCH_CHANGED_DURING_CONFIRM:"switch confirmation retrying",BROKER_HEARTBEAT_TEMPORARILY_MISSING:"broker heartbeat missing",
    IC_EA_EXPORT_NOT_OK:"EA export not ready",CRM_NOT_CONNECTED:"CRM link not connected"};
  const nice=(s)=>String(s||"").replace(/[A-Z][A-Z0-9_]{5,}(:[A-Z_]+)?/g,m=>CODES[m.split(":")[0]]||m.replace(/_/g," ").toLowerCase());
  const why=(s)=>{const raw=String(s||""),codes=raw.match(/[A-Z][A-Z0-9_]{5,}/g)||[];
    let t=raw.replace(/portal switch ON but not confirmed:?\s*/i,"Switch is on, trading paused · ");t=nice(t).replace(/\s*·\s*$/,"");
    t=t.replace(/feed PARTIAL/i,"Price feed partial").replace(/feed OK/i,"Price feed OK");
    return {text:t.charAt(0).toUpperCase()+t.slice(1),code:codes.join(", ")};};
  function unavailable(message,detail){
    timestamp.textContent=message;
    card.classList.remove("arh-live");
    for(const k of Object.keys(fields))show(k,"DOWN","No live data",detail);
  }
  const endpoint=apex?"/apex/api/runtime-health":admin?
     "/account/api/client/admin/runtime-health":"/account/api/client/runtime-health";
  function renderAdmin(d){
    const v=d.v2, closed=v.market_closed;
    const acc=v.accounts||[];
    const rs=worst(acc.map(a=>a.state));
    const sw=(a)=>a.switch_effective===1?"Switch on":a.switch_desired===1?"Switch on, not yet confirmed":"Switch off";
    show("runners",rs,acc.filter(a=>a.state==="OK").length+" of "+acc.length+" runners healthy",
      acc.map(a=>({name:a.label+" "+a.account,state:a.state,
        sub:sw(a)+" · "+(a.broker_open_positions??"–")+" open at broker · "+(a.orders_sent_24h??"–")+" orders in 24 h · checked "+ago(a.last_eval_age_s),
        why:(a.reasons||[]).map(why)})));
    const s=v.signals||{};
    show("signals",s.state||"UNKNOWN","Last scan "+sast(s.last_scan_at)+" · "+ago(s.last_scan_age_s),
      [(s.qualified_plans_24h??"–")+" plans at "+Math.round((s.min_confidence||0.85)*100)+"%+ confidence in the last 24 h",
       s.qualified_now&&s.qualified_now.length?"Qualified now: "+s.qualified_now.join(", "):"No plan qualifies right now",
       (s.runner_orders_sent_24h??"–")+" orders sent by the runners in 24 h",
       "Price feed: "+(s.fresh_symbols??"–")+" of "+(s.symbols??"–")+" markets fresh"+(closed?" · markets closed for the weekend":"")]
       .concat((s.reasons||[]).filter(r=>!/feed/i.test(r)).map(r=>why(r).text)));
    const r=v.risk||{};
    const rows=(r.per_account||[]).map(p=>({name:p.label,state:(p.broker_open??0)===(p.runner_open??0)?"OK":"WARNING",
        sub:(p.broker_open??"–")+" open at broker · "+(p.runner_open??"–")+" tracked by runner · synced "+ago(p.sync_age_s)}));
    show("risk",r.state||"UNKNOWN",(r.broker_open_total??"–")+" open positions at brokers",
      (r.reasons&&r.reasons.length?r.reasons.map(x=>why(x).text):["Broker positions and runner records match"]).concat(rows));
  }
  async function refresh(){
    if(document.hidden)return;
    if(!apex && (host.hidden || (admin && document.getElementById("adminPanel").hidden)))return;
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),5500);
    try{
      const res=await fetch(endpoint,{credentials:"same-origin",cache:"no-store",signal:controller.signal});
      if(res.status===401||res.status===403){unavailable("Sign-in required","Sign in again to load live status");return;}
      if(!res.ok)throw Error("HTTP "+res.status);
      const d=await res.json();
      if(d.schema!=="abutron.apex.runtime_health.readonly.v1"||d.execution_authority!==false)throw Error("bad schema");
      if(d.available!==true){unavailable("Health publisher offline",
          d.reason==="HEALTH_EVIDENCE_STALE"?"Health data is more than 90 seconds old — the health publisher on the server is not running":"Health data unavailable ("+nice(d.reason)+")");return;}
      const tAge=(Date.now()-Date.parse(d.checked_at_utc))/1000;
      timestamp.textContent="Live · updated "+sast(d.checked_at_utc)+" ("+ago(tAge)+")";card.classList.add("arh-live");
      if(d.scope==="AUTHENTICATED_CLIENT_ACCOUNTS_ONLY"){
        const ic=d.accounts?.["IC Markets"]||{};
        const n=ic.connected||0,on=ic.account_controls_on||0;
        show("runners",n?(on?"OK":"WARNING"):"UNKNOWN",n+" connected demo account"+(n===1?"":"s"),on+" with automatic trading on and confirmed");
        show("signals","OK","Research OS scanning","Market research updates every 15 minutes; it is not an order on your account");
        show("risk","OK",String(d.portfolio_ceiling_pct)+"% portfolio ceiling","Stops on your MT5 account remain authoritative");
      }else if(d.v2){
        renderAdmin(d);
      }else{
        unavailable("Health data format outdated","Health publisher is running an old version");
      }
    }catch(e){unavailable("Health data unavailable","Could not reach the health API ("+(e&&e.message||"error")+")");}
    finally{clearTimeout(timer);}
  }
  void refresh();
  setInterval(()=>{void refresh()},30000);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)void refresh();});
  if(!apex){
    const visibilityTarget=admin?document.getElementById("adminPanel"):host;
    if(visibilityTarget)new MutationObserver(()=>{if(!visibilityTarget.hidden)void refresh();})
      .observe(visibilityTarget,{attributes:true,attributeFilter:["hidden"]});
  }
})();
