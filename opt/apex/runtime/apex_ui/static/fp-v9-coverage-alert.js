/* FP Markets V9 coverage transition alert display; read-only. */
(() => {
 "use strict";
 const target=document.getElementById("fpV9CoverageAlert");
 if(!target)return;
 const names=new Set(["0512","1622","1636","2582"]);
 const asUTC=value=>{
   const t=new Date(value);
   return Number.isFinite(t.getTime()) && t.getUTCFullYear()>=2000?
     t.toLocaleString("en-GB",{timeZone:"UTC",dateStyle:"short",timeStyle:"medium"})+" UTC":
     "time unknown";
 };
 const isRecent=value=>{
   const t=new Date(value);
   return Number.isFinite(t.getTime()) && t.getUTCFullYear()>=2000 && (Date.now()-t.getTime())<=30*60*1000;
 };
 function show(payload) {
   const alerts=payload?.coverage_alerts;
   target.replaceChildren();
   if(!alerts || !["ACTIVE","CLEAR"].includes(alerts.status)){
     target.dataset.level="unknown";
     target.textContent="Coverage-loss alert history currently unavailable.";
     return;
   }
   const active=alerts.active||{};
   const loss=Object.entries(active).filter(([name,obj])=>names.has(name)&&obj&&obj.type==="LOST_13_OF_13");
   if(loss.length){
     target.dataset.level="loss";
     const heading=document.createElement("strong");
     heading.textContent="⚠ V9 inference coverage LOST";
     target.appendChild(heading);
     for(const [name,obj] of loss){
       const line=document.createElement("p");
       const symbols=(Array.isArray(obj.missing_symbols)?obj.missing_symbols:[]).slice(0,13);
       line.textContent="FP DEMO "+name+": previously verified 13/13 → incomplete. "+
         (symbols.length?"Missing: "+symbols.join(", ")+". ":"")+
         String(obj.reason||"Verified broker feed unavailable")+
         " · since "+asUTC(obj.raised_at_utc)+
         " · "+String(obj.id||"");
       target.appendChild(line);
     }
     return;
   }
   const history=Array.isArray(alerts.history)?alerts.history:[];
   const last=history.length?history[0]:null;
   if(last?.type==="FIRST_13_OF_13" && isRecent(last.at_utc)){
     target.dataset.level="recovered";
     target.textContent="★ FP DEMO "+last.account+" reached verified 13/13 for the first time · "+
       asUTC(last.at_utc)+" · "+String(last.id||"");
   }else if(last?.type==="RECOVERED_13_OF_13" && isRecent(last.at_utc)){
     target.dataset.level="recovered";
     target.textContent="✓ FP DEMO "+last.account+" restored to verified 13/13 · "+
       asUTC(last.at_utc)+" · "+String(last.id||"");
   }else{
     target.dataset.level="clear";
     const armed=alerts.armed||{};
     const total=["0512","1622","1636","2582"].filter(name=>armed[name]===true).length;
     target.textContent=total===0?
       "No active coverage-loss alerts. Alerts arm automatically after the first verified 13/13 for an inference-monitored account.":
       "✓ No active coverage-loss alerts. Monitoring "+total+" previously certified account"+(total===1?"":"s")+".";
   }
 }
 // The authenticated status widget owns the periodic fetch. It will call this
 // function after each response, avoiding a second network poll or alert spam.
 window.abutronRenderFpV9CoverageAlert=show;
})();
