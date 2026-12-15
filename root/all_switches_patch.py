import ast,os,re
def patch(path, edits):
    s=open(path).read()
    for old,new in edits:
        assert s.count(old)==1, (path,"anchor count",s.count(old),old[:80])
        s=s.replace(old,new,1)
    if path.endswith(".py"): ast.parse(s)
    st=os.stat(path); open(path,"w").write(s); os.chown(path,st.st_uid,st.st_gid); os.chmod(path,st.st_mode&0o7777); print("patched",path)

# ---- bot-switch account list (portal-readable, no secrets)
env={}
for l in open("/etc/abutron/tg-copier.env"):
    l=l.strip()
    if l and not l.startswith("#") and "=" in l: k,v=l.split("=",1); env[k]=v
accts=[a.strip() for a in env["ACCOUNTS"].split(",") if a.strip()]
lines=["# pt443u/pt444u (David Walker 9 Dec 2026): the portal 'Automatic trading' switch is the real control for these connections.",
       "# <connection id> <bots that trade it>. Ultima has its own branch in apex_trading_controls.py and is not listed here."]
for a in accts:
    if a=="ULTIMA": continue
    kind=env.get("ACCT_%s_KIND"%a,"IC").upper(); cid=env["ACCT_%s_CID"%a]; assert len(cid)==32
    bots="VIP copier, SMC bot" + (", Callisto, MACROSS runner" if kind=="IC" else "")
    lines.append("%s %s"%(cid,bots))
open("/etc/abutron/bot-switch-accounts","w").write("\n".join(lines)+"\n"); os.chmod("/etc/abutron/bot-switch-accounts",0o644); print("wrote bot-switch-accounts:",len(lines)-2,"connections")

# ---- portal
P="/opt/apex-client-portal/apex_trading_controls.py"
patch(P,[
('''def _ultima_allowed(cid):''',
'''# pt444u (David Walker 9 Dec 2026 "for all broker accounts its very important"): every account an Abutron bot trades is listed in
# BOT_FILE; its switch (desired_enabled) is the ON/OFF the copier, SMC bot, Callisto and MACROSS runner obey. effective_enabled stays owned
# by the legacy native readiness confirmers (they only gate the old V2/V9 native engines). LIVE accounts no bot trades are NOT listed:
# their switch can only record a request / block; switching them ON never starts a bot.
BOT_FILE="/etc/abutron/bot-switch-accounts"
def _bot_accounts():
    out={}
    try:
        with open(BOT_FILE,encoding="utf-8") as fh:
            for x in fh:
                x=x.strip()
                if not x or x.startswith("#"):continue
                p=x.split(None,1)
                if len(p[0])==32 and p[0]!=ULTIMA_CID:out[p[0]]=(p[1] if len(p)>1 else "Abutron bots")
    except OSError:
        pass
    return out
def _ultima_allowed(cid):'''),
('''    for rid,broker,platform,env,reference,server,status in pending:\n''',
'''    bots_=_bot_accounts()
    for r_ in records:
        rid_=r_.get("id")
        if rid_ in bots_:
            row_=next((x for x in linked if x[0]==rid_),None)
            if row_ is None:continue
            des_=bool(row_[8])
            r_.update(requested_enabled=des_,trading_enabled=des_,crm_switch_effective=des_,bot_controlled=True,bots=bots_[rid_],
                      native_v2_effective=bool(row_[9]),execution_status="SWITCH_CONTROLS_ABUTRON_BOTS")
            if r_["control_available"]:
                r_["note"]=(("Automatic trading is ON: Abutron bots (%s) may place new orders on this account. Switch OFF to stop new orders and cancel the bots' pending orders; open positions are never closed or changed." if des_ else
                             "Automatic trading is OFF: Abutron bots (%s) place no new orders on this account. Switch ON to let them trade.")%bots_[rid_])
        elif rid_!=ULTIMA_CID and r_.get("environment")=="LIVE" and r_.get("control_available"):
            r_["note"]="LIVE account: no Abutron bot trades this account. Switching ON only records your request and does NOT start any bot; OFF blocks any bot from trading it."
    for rid,broker,platform,env,reference,server,status in pending:
'''),
('''def change_control(handler, connect, user_id, cid, payload):\n''',
'''def _bot_switch(handler,db,user_id,cid,enabled,state,verified,binding,now,bots):
    def audit(req,outcome):
        db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",(user_id,cid,req,outcome,now))
    if enabled:
        if state!="CONNECTED" or not verified or not binding:
            audit(1,"DENIED_NOT_CONNECTED")
            return handler.reply(409,{"error":"MT5 is not connected; trading stays OFF."})
        db.execute("INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error) VALUES(?,1,0,?,NULL) ON CONFLICT(connection_id) DO UPDATE SET desired_enabled=1,updated_at=excluded.updated_at",(cid,now))
        audit(1,"BOT_SWITCH_ON")
        return handler.reply(200,{"connection_id":cid,"requested_enabled":True,"trading_enabled":True,"status":"ON",
            "message":"Automatic trading is ON. Abutron bots (%s) can place new orders on this account within about 10 seconds."%bots})
    db.execute("INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error) VALUES(?,0,0,?,NULL) ON CONFLICT(connection_id) DO UPDATE SET desired_enabled=0,effective_enabled=0,updated_at=excluded.updated_at",(cid,now))
    audit(0,"BOT_SWITCH_OFF")
    return handler.reply(200,{"connection_id":cid,"requested_enabled":False,"trading_enabled":False,"status":"OFF",
        "message":"Automatic trading is OFF. No new bot orders; the bots' pending orders are cancelled and open positions are left untouched."})

def change_control(handler, connect, user_id, cid, payload):
'''),
('''            return _ultima_switch(handler,db,user_id,cid,enabled,state,verified,binding,now)\n''',
'''            return _ultima_switch(handler,db,user_id,cid,enabled,state,verified,binding,now)\n        bots_=_bot_accounts()\n        if cid in bots_:\n            return _bot_switch(handler,db,user_id,cid,enabled,state,verified,binding,now,bots_[cid])\n'''),
])

# ---- copier
C="/opt/abutron-tg/copier.py"
patch(C,[
('def um_switch(cid):\n','def um_switch(cid, need_eff=True):\n'),
('        elif r[0] == 1 and r[1] == 1: return True, ""\n','        elif r[0] == 1 and (r[1] == 1 or not need_eff): return True, ""\n'),
('def prof(acct): return PROF[KIND.get(acct, "IC")]\n',
 'def acct_switch(acct):\n    """pt444u (David Walker 9 Dec 2026 "for all broker accounts"): every copier/SMC account obeys its own portal switch, fail safe OFF.\n    Ultima: desired AND effective (portal-owned). Others: desired_enabled=1 (effective is owned by the legacy native readiness confirmers)."""\n    return um_switch(CIDS.get(acct, ""), need_eff=(KIND.get(acct) == "UM"))\ndef prof(acct): return PROF[KIND.get(acct, "IC")]\n'),
('    if KIND.get(acct) == "UM":   # portal switch gates EVERY Ultima action (new orders, follow-ups, trailing); other accounts unchanged\n        on, why = um_switch(cid)\n',
 '    if True:   # pt443u/pt444u: the portal switch gates EVERY action on EVERY account (new orders, follow-ups, trailing, cancels)\n        on, why = acct_switch(acct)\n'),
('    k = killed(acct) or not PLACE_ORDERS; sw_off = False\n',
 '    k = killed(acct) or not PLACE_ORDERS; sw_off = False\n    if not k:   # pt444u: every account follows its portal switch (OFF: ENABLE removed + KILL flag = EA cancels own pendings; unreadable: ENABLE removed only)\n        on, why = acct_switch(acct)\n        if not on: k = True; sw_off = (why == "PORTAL_SWITCH_OFF")\n'),
('        except Refuse as ex: k = True; sw_off = (str(ex) == "PORTAL_SWITCH_OFF")\n',
 '        except Refuse as ex: k = True; sw_off = sw_off or (str(ex) == "PORTAL_SWITCH_OFF")\n'),
('    try:   # SMC bot (abutron-smc-bot.service) status, merged read-only\n',
 '    for acct in ACCOUNTS:   # pt444u: per-account portal switch state\n        try:\n            on_, why_ = acct_switch(acct); s["accounts"].setdefault(acct, {}).update(switch="ON" if on_ else "OFF", switch_reason=why_)\n        except Exception: pass\n    try:   # SMC bot (abutron-smc-bot.service) status, merged read-only\n'),
])

# ---- smc
S="/opt/abutron-smc/smc_bot.py"
s=open(S).read()
m=re.search(r'            if CP\.KIND\.get\(acct\) == "UM":[^\n]*\n                _on, _why = CP\.um_switch\(CP\.CIDS\[acct\]\)\n',s)
assert m and s.count(m.group(0))==1
patch(S,[(m.group(0),'            if True:   # pt443u/pt444u: every account trades only while its portal Automatic-trading switch is ON (fail safe OFF)\n                _on, _why = CP.acct_switch(acct)\n')])
