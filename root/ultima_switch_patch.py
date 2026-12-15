import re,ast,sys
def patch(path, edits):
    s=open(path).read()
    for old,new in edits:
        assert s.count(old)==1, (path, "anchor count", s.count(old), old[:70])
        s=s.replace(old,new,1)
    if path.endswith(".py"): ast.parse(s)
    open(path,"w").write(s); print("patched",path)

# ---------- portal: apex_trading_controls.py
P="/opt/apex-client-portal/apex_trading_controls.py"
patch(P,[
("import apex_crm_license_policy as license_policy\n",
'''import apex_crm_license_policy as license_policy

# David Walker 9 Dec 2026 (pt443u "that switch must control the bot"): for THIS ONE Ultima Markets LIVE connection the portal
# "Automatic trading" switch is the real control of the VIP copier and SMC bot (they read desired_enabled AND effective_enabled).
# Owner-only (the reserved ABUTRON administrator account) and allow-listed; every other broker/account keeps the old behaviour.
ULTIMA_CID="f5cc65f382154bf915ffcfd3238c1c60"
ULTIMA_OWNER="4fd8991981000ffa4fa0b1c233c5195c"
ULTIMA_ALLOW="/etc/abutron/ultima-live-trading.allow"
def _ultima_allowed(cid):
    try:
        with open(ULTIMA_ALLOW,encoding="utf-8") as fh:
            return cid in {x.strip() for x in fh if x.strip() and not x.startswith("#")}
    except OSError:
        return False
'''),
("    for rid,broker,platform,env,reference,server,status in pending:\n",
'''    for r_ in records:
        if r_.get("id")==ULTIMA_CID:
            row_=next((x for x in linked if x[0]==ULTIMA_CID),None)
            if row_ is None:continue
            des_,eff_=bool(row_[8]),bool(row_[9]); on_=des_ and eff_
            r_.update(requested_enabled=des_,trading_enabled=on_,crm_switch_effective=on_,bot_controlled=True,
                      execution_status="SWITCH_CONTROLS_VIP_COPIER_AND_SMC_BOT")
            if r_["control_available"]:
                r_["note"]=("Ultima Markets LIVE connected. Automatic trading is ON: the copier and SMC bot may place new orders on this account. Switch OFF to stop new orders (open positions are never closed or changed by the switch)." if on_ else
                            "Ultima Markets LIVE connected. Automatic trading was ON but is paused (broker session was re-verified). Switch OFF and ON again to resume." if des_ else
                            "Ultima Markets LIVE connected. Automatic trading is OFF for this account: no new orders are placed. Switch ON to let the copier and SMC bot trade it.")
    for rid,broker,platform,env,reference,server,status in pending:
'''),
("def change_control(handler, connect, user_id, cid, payload):\n",
'''def _ultima_switch(handler,db,user_id,cid,enabled,state,verified,binding,now):
    def audit(req,outcome):
        db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",(user_id,cid,req,outcome,now))
    if user_id!=ULTIMA_OWNER:
        audit(1 if enabled else 0,"DENIED_ULTIMA_OWNER_ONLY")
        return handler.reply(403,{"error":"This account control is reserved for the ABUTRON administrator."})
    if enabled:
        if state!="CONNECTED" or not verified or not str(binding or "").startswith("abutron-client-mt5-"):
            audit(1,"DENIED_ULTIMA_NOT_CONNECTED")
            return handler.reply(409,{"error":"The Ultima MT5 session is not connected and verified; trading stays OFF."})
        if not _ultima_allowed(cid):
            audit(1,"DENIED_ULTIMA_NOT_ALLOWLISTED")
            return handler.reply(403,{"error":"Ultima LIVE trading is not allow-listed; trading stays OFF."})
        db.execute("INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error) VALUES(?,1,1,?,NULL) ON CONFLICT(connection_id) DO UPDATE SET desired_enabled=1,effective_enabled=1,updated_at=excluded.updated_at,last_error=NULL",(cid,now))
        audit(1,"ULTIMA_SWITCH_ON_COPIER_SMC")
        return handler.reply(200,{"connection_id":cid,"requested_enabled":True,"trading_enabled":True,"status":"ON",
            "message":"Automatic trading is ON for Ultima Markets LIVE. The VIP copier and SMC bot can place new orders (they pick this up within about 10 seconds)."})
    db.execute("INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error) VALUES(?,0,0,?,NULL) ON CONFLICT(connection_id) DO UPDATE SET desired_enabled=0,effective_enabled=0,updated_at=excluded.updated_at,last_error=NULL",(cid,now))
    audit(0,"ULTIMA_SWITCH_OFF_COPIER_SMC")
    return handler.reply(200,{"connection_id":cid,"requested_enabled":False,"trading_enabled":False,"status":"OFF",
        "message":"Automatic trading is OFF for Ultima Markets LIVE. No new orders are placed; open positions are left untouched."})

def change_control(handler, connect, user_id, cid, payload):
'''),
("        state,broker,environment,verified,binding,effective=row\n        now=int(time.time())\n",
"        state,broker,environment,verified,binding,effective=row\n        now=int(time.time())\n        if cid==ULTIMA_CID and broker==\"Ultima Markets\" and environment==\"LIVE\":\n            return _ultima_switch(handler,db,user_id,cid,enabled,state,verified,binding,now)\n"),
])

# ---------- portal: client UI text
patch("/var/www/apex-landing/account/client/client.js",[
('state.textContent=active?"CRM ON · BROKER CHECK":pending?"PENDING":stopping?"STOPPING":"OFF";',
 'state.textContent=active?(entry.bot_controlled===true?"ON":"CRM ON · BROKER CHECK"):pending?(entry.bot_controlled===true?"PAUSED":"PENDING"):stopping?"STOPPING":"OFF";'),
])
s=open("/var/www/apex-landing/account/client/index.html").read()
assert s.count("-live-trading-switch\"")==1
open("/var/www/apex-landing/account/client/index.html","w").write(s.replace("-live-trading-switch\"","-live-trading-switch-ultima2\"",1)); print("patched index.html")

# ---------- portal: ultima status label
patch("/opt/apex-client-portal/abutron_ultima_portal.py",[
('        trading=False\n        try:',
 '        trading=False;reason=""\n        try:'),
('            trading=bool(hit and hit[0].get("trading") is True and time.time()-int(d.get("t",0))<60)\n',
 '            trading=bool(hit and hit[0].get("trading") is True and time.time()-int(d.get("t",0))<60)\n            reason=str((hit[0].get("reason") if hit else "") or "")\n'),
('        state,label=("TRADING","Connected — trading") if trading else ("CONNECTED","Connected — not trading yet")\n',
 '        state,label=("TRADING","Connected — trading") if trading else (("CONNECTED","Connected — automatic trading is OFF (use the switch in Trading accounts)") if reason.startswith("PORTAL_SWITCH") else ("CONNECTED","Connected — not trading yet"))\n'),
])

# ---------- copier.py
C="/opt/abutron-tg/copier.py"
patch(C,[
("def prof(acct): return PROF[KIND.get(acct, \"IC\")]\n",
'''SW_LOGGED = {}
def um_switch(cid):
    """David Walker 9 Dec 2026 (pt443u "that switch must control the bot"): the portal 'Automatic trading' switch of the Ultima LIVE account.
    -> (True, "") only when apex_trade_controls has desired_enabled=1 AND effective_enabled=1. Anything else (OFF, row missing, DB unreadable) = OFF (fail safe)."""
    why = "PORTAL_SWITCH_UNREADABLE"
    try:
        db = sqlite3.connect("file:%s?mode=ro" % CRM_DB, uri=True, timeout=3)
        try:
            db.execute("PRAGMA query_only=ON")
            r = db.execute("SELECT desired_enabled,effective_enabled FROM apex_trade_controls WHERE connection_id=?", (cid,)).fetchone()
        finally: db.close()
        if r is None: why = "PORTAL_SWITCH_ROW_MISSING"
        elif r[0] == 1 and r[1] == 1: return True, ""
        else: why = "PORTAL_SWITCH_OFF"
    except Exception as ex:
        k = type(ex).__name__ + ":" + str(ex)[:120]
        if time.time() - SW_LOGGED.get(k, 0) > 60:
            SW_LOGGED[k] = time.time()
            try: jlog("errors.jsonl", dict(where="um_switch", err=k, treated_as="OFF"))
            except Exception: pass
    return False, why
def prof(acct): return PROF[KIND.get(acct, "IC")]
'''),
('    if row[3] != "CONNECTED" or not row[5] or row[6] != "approved": raise Refuse("CRM_NOT_CONNECTED")\n    return str(row[4])\n',
 '    if row[3] != "CONNECTED" or not row[5] or row[6] != "approved": raise Refuse("CRM_NOT_CONNECTED")\n    if KIND.get(acct) == "UM":   # portal switch gates EVERY Ultima action (new orders, follow-ups, trailing); other accounts unchanged\n        on, why = um_switch(cid)\n        if not on: raise Refuse(why)\n    return str(row[4])\n'),
('def sync_flags(acct):\n    k = killed(acct) or not PLACE_ORDERS\n    if not k and prof(acct).get("env", "DEMO") != "DEMO":   # LIVE: EA stays disabled until the CRM row is CONNECTED + allow-listed\n        try: crm_login(acct)\n        except Exception: k = True\n    put_flag(acct, "ABXVP_KILL_V1.txt", killed(acct)); put_flag(acct, "ABXVP_ENABLE_V1.txt", not k)\n',
 'def sync_flags(acct):\n    k = killed(acct) or not PLACE_ORDERS; sw_off = False\n    if not k and prof(acct).get("env", "DEMO") != "DEMO":   # LIVE: EA stays disabled until the CRM row is CONNECTED + allow-listed (+ Ultima: portal switch ON)\n        try: crm_login(acct)\n        except Refuse as ex: k = True; sw_off = (str(ex) == "PORTAL_SWITCH_OFF")\n        except Exception: k = True\n    # Ultima switch OFF: remove ENABLE and raise the KILL flag (EA then cancels only its own VIP pendings and rejects requests; open positions are never touched)\n    put_flag(acct, "ABXVP_KILL_V1.txt", killed(acct) or sw_off); put_flag(acct, "ABXVP_ENABLE_V1.txt", not k)\n'),
('    out = dict(t=int(time.time()), accounts={})\n',
 '    out = dict(t=int(time.time()), accounts={}); SW = {}\n'),
('        a = s["accounts"].get(acct, {})\n        out["accounts"][acct] = dict(cid=CIDS[acct], trading=bool("error" not in a and',
 '        a = s["accounts"].get(acct, {}); SW[acct] = um_switch(CIDS[acct])\n        out["accounts"][acct] = dict(cid=CIDS[acct], trading=bool(SW[acct][0] and "error" not in a and'),
('    ULTIMA_STATUS.parent.mkdir(exist_ok=True)\n',
 '    for acct_, (on_, why_) in SW.items():   # portal switch state wins the reported reason\n        out["accounts"][acct_]["switch"] = "ON" if on_ else "OFF"\n        if not on_: out["accounts"][acct_]["reason"] = why_\n    ULTIMA_STATUS.parent.mkdir(exist_ok=True)\n'),
])

patch("/opt/abutron-smc/smc_bot.py",[
('            if CP.killed(acct): res[acct] = "SKIP_COPIER_KILL_FILE"; continue\n',
 '            if CP.killed(acct): res[acct] = "SKIP_COPIER_KILL_FILE"; continue\n            if CP.KIND.get(acct) == "UM":   # pt443u: Ultima trades only while the portal Automatic-trading switch is ON (fail safe OFF)\n                _on, _why = CP.um_switch(CP.CIDS[acct])\n                if not _on: res[acct] = "SKIP_" + _why; continue\n'),
])
