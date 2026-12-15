f='/var/www/apex-landing/account/client/client-health.js'
s=open(f).read()
a=s.index(' function renderRecent(h){'); b=s.index(' /* Mobile: label each table cell')
new=''' function renderRecent(h){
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
   li.append(el("span","",sast(x.time_utc)+" \u00b7 "+x.symbol+" \u00b7 "+x.acct),el("strong",m>=0?"abx-okt":"abx-badt",(x.cur==="USD"||!x.cur)?usd(m):(m>=0?"+":"\u2212")+Math.abs(m).toFixed(2)+" "+x.cur));
   list.append(li);
  }
  if(bal){const bp=bal.querySelector("p");if(bp)bp.textContent=accts.map(a=>a.account_masked+": balance "+((a.currency==="USD"||!a.currency)?usd(a.balance):a.balance.toFixed(2)+" "+a.currency)+" \u00b7 equity "+((a.currency==="USD"||!a.currency)?usd(a.equity):a.equity.toFixed(2)+" "+a.currency)+" \u00b7 open "+(a.positions||[]).length).join("  |  ");}
 }

'''
s=s[:a]+new+s[b:]
o='fetch("/account/api/client/fp-native-history",{credentials:"same-origin",cache:"no-store"})]);'
assert s.count(o)==1
s=s.replace(o,'fetch("/account/api/client/trade-history",{credentials:"same-origin",cache:"no-store"})]);')
open(f,'w').write(s); print("client-health patched")
