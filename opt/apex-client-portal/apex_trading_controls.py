"""APEX per-client MT5 trading controls.

Only trusted broker workers may provision confirmed connections. A client cannot
turn trading ON until an independently wired execution bridge confirms it.
This module never touches the existing APEX source trading engine.
"""
import re, sqlite3, time
import apex_crm_license_policy as license_policy

# David Walker 9 Dec 2026 (pt443u "that switch must control the bot"): for THIS ONE Ultima Markets LIVE connection the portal
# "Automatic trading" switch is the real control of the VIP copier and SMC bot (they read desired_enabled AND effective_enabled).
# Owner-only (the reserved ABUTRON administrator account) and allow-listed; every other broker/account keeps the old behaviour.
ULTIMA_CID="f5cc65f382154bf915ffcfd3238c1c60"
ULTIMA_OWNER="4fd8991981000ffa4fa0b1c233c5195c"
ULTIMA_ALLOW="/etc/abutron/ultima-live-trading.allow"
# David Walker 10 Dec 2026 22:32 SAST ("Yes, set up JustMarkets 3304 for bot trading"): JustMarkets 3304 LIVE gets the same owner-only, allow-listed
# switch as Ultima (desired AND effective). The copier, SMC bot and the JM trader EA (range scalper) obey it; OFF = no new orders.
JM_CID="8fc2da24c2eca29ff1c759a6ea210c55"
JM_ALLOW="/etc/abutron/justmarkets-live-trading.allow"
# pt444u (David Walker 9 Dec 2026 "for all broker accounts its very important"): every account an Abutron bot trades is listed in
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
                if len(p[0])==32 and p[0] not in (ULTIMA_CID,JM_CID):out[p[0]]=(p[1] if len(p)>1 else "Abutron bots")
    except OSError:
        pass
    return out
def _jm_allowed(cid):
    try:
        with open(JM_ALLOW,encoding="utf-8") as fh:
            return cid in {x.strip() for x in fh if x.strip() and not x.startswith("#")}
    except OSError:
        return False
def _ultima_allowed(cid):
    try:
        with open(ULTIMA_ALLOW,encoding="utf-8") as fh:
            return cid in {x.strip() for x in fh if x.strip() and not x.startswith("#")}
    except OSError:
        return False

def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS apex_mt5_connections(
       id TEXT PRIMARY KEY,
       account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
       broker TEXT NOT NULL CHECK(broker IN ('Deriv','IC Markets','FP Markets')),
       environment TEXT NOT NULL CHECK(environment IN ('DEMO','LIVE')),
       account_reference TEXT NOT NULL, broker_server TEXT NOT NULL,
       status TEXT NOT NULL CHECK(status IN ('CONNECTING','CONNECTED','DISCONNECTED','ERROR')),
       broker_verified_at INTEGER, worker_binding TEXT,
       created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
       UNIQUE(account_id,broker,environment,account_reference,broker_server)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS apex_mt5_connections_owner ON apex_mt5_connections(account_id,status)")
    # Separate intent record for real-money accounts. Not an order permission:
    # every existing live order caller still sees desired=0/effective=0.
    db.execute('''CREATE TABLE IF NOT EXISTS apex_live_trading_requests(
       connection_id TEXT PRIMARY KEY REFERENCES apex_mt5_connections(id) ON DELETE CASCADE,
       requested_enabled INTEGER NOT NULL CHECK(requested_enabled IN (0,1)),
       updated_at INTEGER NOT NULL,
       status TEXT NOT NULL
    )''')
    db.execute("""CREATE TABLE IF NOT EXISTS apex_trade_controls(
       connection_id TEXT PRIMARY KEY REFERENCES apex_mt5_connections(id) ON DELETE CASCADE,
       desired_enabled INTEGER NOT NULL DEFAULT 0 CHECK(desired_enabled IN (0,1)),
       effective_enabled INTEGER NOT NULL DEFAULT 0 CHECK(effective_enabled IN (0,1)),
       updated_at INTEGER NOT NULL,
       last_error TEXT
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS apex_trade_control_audit(
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       account_id TEXT NOT NULL, connection_id TEXT NOT NULL,
       requested_enabled INTEGER NOT NULL CHECK(requested_enabled IN (0,1)),
       outcome TEXT NOT NULL, occurred_at INTEGER NOT NULL
    )""")

def list_controls(handler, connect, user_id):
    with connect() as db:
        linked=db.execute("""SELECT c.id,c.broker,c.environment,c.account_reference,
             c.broker_server,c.status,c.broker_verified_at,c.worker_binding,
             COALESCE(t.desired_enabled,0),COALESCE(t.effective_enabled,0),
             COALESCE(l.requested_enabled,0)
             FROM apex_mt5_connections c LEFT JOIN apex_trade_controls t
             ON c.id=t.connection_id
             LEFT JOIN apex_live_trading_requests l ON l.connection_id=c.id
             WHERE c.account_id=? ORDER BY c.created_at DESC""",(user_id,)).fetchall()
        pending=db.execute("""SELECT id,broker,platform,environment,account_reference,broker_server,status
                              FROM broker_link_requests WHERE account_id=?
                              ORDER BY created_at DESC LIMIT 30""",(user_id,)).fetchall()
    records=[]
    for cid,broker,env,reference,server,state,verified,binding,desired,effective,live_intent in linked:
        ready=(state=="CONNECTED" and verified is not None and bool(binding))
        requested=bool(live_intent) if env=="LIVE" else bool(desired)
        is_live_pending=env=="LIVE" and requested and not effective
        records.append(dict(id=cid,broker=broker,platform="MT5",environment=env,
                            account_reference=reference,broker_server=server,connection_status=state,
                            trading_enabled=bool(effective),requested_enabled=requested,
                            crm_switch_effective=bool(effective),
                            broker_execution_verified=None,execution_status="NOT_ATTESTED_BY_CRM",
                            control_available=bool(ready),is_verified=bool(verified),
                            note=("LIVE ON requested. No real-money orders are enabled: a separate verified LIVE broker execution bridge and risk authorization are required." if is_live_pending else
                                  "Trading authorization requested. Orders remain OFF until the native V2 executor confirms account readiness and approved cutover." if desired and not effective else
                                  (f"{broker} {env} connected. CRM switch is ON for this account. A working APEX-to-broker order path, current broker receipts and SL/TP or trailing-stop execution are NOT confirmed by this switch." if effective else f"{broker} {env} connected. Automatic trading is OFF for this account.") if ready else
                                  "Connect and verify this MT5 account before requesting trading.")))
    for r_ in records:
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
    for r_ in records:
        if r_.get("id")==JM_CID:
            row_=next((x for x in linked if x[0]==JM_CID),None)
            if row_ is None:continue
            des_,eff_=bool(row_[8]),bool(row_[9]); on_=des_ and eff_
            r_.update(requested_enabled=des_,trading_enabled=on_,crm_switch_effective=on_,bot_controlled=True,
                      execution_status="SWITCH_CONTROLS_VIP_COPIER_SMC_BOT_AND_RANGE_SCALPER")
            if r_["control_available"]:
                r_["note"]=("JustMarkets LIVE (cent account, USC) connected. Automatic trading is ON: the VIP copier, SMC bot and Abutron range scalper may place new orders. Switch OFF to stop new orders (open positions are never closed or changed by the switch)." if on_ else
                            "JustMarkets LIVE connected. Automatic trading was ON but is paused (broker session was re-verified). Switch OFF and ON again to resume." if des_ else
                            "JustMarkets LIVE (cent account, USC) connected. Automatic trading is OFF: no new orders are placed. Switch ON to let the VIP copier, SMC bot and Abutron range scalper trade it.")
    bots_=_bot_accounts()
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
        elif rid_ not in (ULTIMA_CID,JM_CID) and r_.get("environment")=="LIVE" and r_.get("control_available"):
            r_["note"]="LIVE account: no Abutron bot trades this account. Switching ON only records your request and does NOT start any bot; OFF blocks any bot from trading it."
    for rid,broker,platform,env,reference,server,status in pending:
        records.append(dict(id=rid,broker=broker,platform=platform,environment=env,
                            account_reference=reference,broker_server=server,
                            connection_status="NOT_CONNECTED",trading_enabled=False,
                            requested_enabled=False,control_available=False,is_verified=False,
                            note="Broker connection pending. Trading is OFF."))
    return handler.reply(200,{"controls":records,"policy":"Independent per-account CRM control. ON is a request/activation state, NOT proof of a broker-executed order; verify current native receipts separately."})

def _ic_demo_allowed(broker, environment, cid):
    if broker!="IC Markets" or environment!="DEMO":
        return False
    try:
        with open("/etc/abutron/ic-demo-trading.allow", encoding="utf-8") as fh:
            ids={x.strip() for x in fh if x.strip() and not x.startswith("#")}
    except OSError:
        return False
    return cid in ids

def _ultima_switch(handler,db,user_id,cid,enabled,state,verified,binding,now):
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

def _jm_switch(handler,db,user_id,cid,enabled,state,verified,binding,now):
    def audit(req,outcome):
        db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",(user_id,cid,req,outcome,now))
    if user_id!=ULTIMA_OWNER:
        audit(1 if enabled else 0,"DENIED_JM_OWNER_ONLY")
        return handler.reply(403,{"error":"This account control is reserved for the ABUTRON administrator."})
    if enabled:
        if state!="CONNECTED" or not verified or not str(binding or "").startswith("abutron-client-mt5-"):
            audit(1,"DENIED_JM_NOT_CONNECTED")
            return handler.reply(409,{"error":"The JustMarkets MT5 session is not connected and verified; trading stays OFF."})
        if not _jm_allowed(cid):
            audit(1,"DENIED_JM_NOT_ALLOWLISTED")
            return handler.reply(403,{"error":"JustMarkets LIVE trading is not allow-listed; trading stays OFF."})
        db.execute("INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error) VALUES(?,1,1,?,NULL) ON CONFLICT(connection_id) DO UPDATE SET desired_enabled=1,effective_enabled=1,updated_at=excluded.updated_at,last_error=NULL",(cid,now))
        audit(1,"JM_SWITCH_ON_COPIER_SMC")
        return handler.reply(200,{"connection_id":cid,"requested_enabled":True,"trading_enabled":True,"status":"ON",
            "message":"Automatic trading is ON for JustMarkets LIVE. The VIP copier, SMC bot and Abutron range scalper can place new orders (they pick this up within about 10 seconds)."})
    db.execute("INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error) VALUES(?,0,0,?,NULL) ON CONFLICT(connection_id) DO UPDATE SET desired_enabled=0,effective_enabled=0,updated_at=excluded.updated_at,last_error=NULL",(cid,now))
    audit(0,"JM_SWITCH_OFF_COPIER_SMC")
    return handler.reply(200,{"connection_id":cid,"requested_enabled":False,"trading_enabled":False,"status":"OFF",
        "message":"Automatic trading is OFF for JustMarkets LIVE. No new orders are placed; open positions are left untouched."})

def _bot_switch(handler,db,user_id,cid,enabled,state,verified,binding,now,bots):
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
    if set(payload)!={"enabled"} or type(payload.get("enabled")) is not bool:
        return handler.reply(422,{"error":"The enabled field must be true or false."})
    enabled=payload["enabled"]
    with connect() as db:
        row=db.execute("""SELECT c.status,c.broker,c.environment,c.broker_verified_at,c.worker_binding,
                     COALESCE(t.effective_enabled,0)
                     FROM apex_mt5_connections c LEFT JOIN apex_trade_controls t
                     ON c.id=t.connection_id WHERE c.id=? AND c.account_id=?""",(cid,user_id)).fetchone()
        if row is None:
            pending=db.execute("SELECT 1 FROM broker_link_requests WHERE id=? AND account_id=?",(cid,user_id)).fetchone()
            if pending:
                return handler.reply(409,{"error":"MT5 account is not connected; trading remains OFF."})
            return handler.reply(404,{"error":"Account connection not found."})
        state,broker,environment,verified,binding,effective=row
        now=int(time.time())
        if cid==ULTIMA_CID and broker=="Ultima Markets" and environment=="LIVE":
            return _ultima_switch(handler,db,user_id,cid,enabled,state,verified,binding,now)
        if cid==JM_CID and broker=="JustMarkets" and environment=="LIVE":
            return _jm_switch(handler,db,user_id,cid,enabled,state,verified,binding,now)
        bots_=_bot_accounts()
        if cid in bots_:
            return _bot_switch(handler,db,user_id,cid,enabled,state,verified,binding,now,bots_[cid])
        if enabled:
            # AF-76 (David 3 Dec 2026 20:16 SAST): IC Markets DEMO only for allow-listed connections
            # (/etc/abutron/ic-demo-trading.allow); IC LIVE and every other IC account stay unsupported.
            if (broker not in ("Deriv","FP Markets") and not _ic_demo_allowed(broker,environment,cid)) or environment not in ("DEMO","LIVE"):
                db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                           (user_id,cid,1,"DENIED_UNSUPPORTED_BROKER",now))
                return handler.reply(403,{"error":"No verified automated execution bridge is available for this broker."})
            if effective:
                return handler.reply(200,{"connection_id":cid,"trading_enabled":True,"requested_enabled":True,"status":"ON_ALREADY"})
            decision=license_policy.connection_decision(db,user_id,cid)
            if environment=="DEMO" and (decision is None or not decision["license_allows_new_entries"]):
                db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                           (user_id,cid,1,"DENIED_CUSTOMER_OR_BROKER_LICENSE",now))
                return handler.reply(403,{"error":"A valid customer license and assigned broker-account seat are required for new trades. Trading remains OFF.",
                                          "reason_codes":decision["reason_codes"] if decision else ["UNKNOWN_CONNECTION"],
                                          "protective_exit_rights_preserved":True})
            # The authenticated customer may request LIVE ON, but such intent
            # lives OUTSIDE apex_trade_controls: no old order-dispatcher may
            # interpret the request as executable permission. This status
            # never claims a real order or grants live trading authority.
            if environment=="LIVE":
                if state!="CONNECTED" or not verified or not binding:
                    db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                               (user_id,cid,1,"DENIED_LIVE_ACCOUNT_NOT_CONNECTED",now))
                    return handler.reply(409,{"error":"Authenticate this LIVE MT5 account before requesting trading."})
                db.execute('''INSERT INTO apex_live_trading_requests(connection_id,requested_enabled,updated_at,status)
                    VALUES(?,1,?,'AWAITING_VERIFIED_LIVE_ORDER_BRIDGE')
                    ON CONFLICT(connection_id) DO UPDATE SET requested_enabled=1,updated_at=excluded.updated_at,status=excluded.status''',
                    (cid,now))
                db.execute('''INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error)
                    VALUES(?,0,0,?,'LIVE_NATIVE_ORDER_BRIDGE_NOT_AUTHORIZED')
                    ON CONFLICT(connection_id) DO UPDATE SET
                    desired_enabled=0,effective_enabled=0,updated_at=excluded.updated_at,last_error=excluded.last_error''',
                    (cid,now))
                db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                           (user_id,cid,1,"CUSTOMER_REQUESTED_LIVE_ACTIVATION_PENDING_BROKER_BRIDGE",now))
                return handler.reply(202,{"connection_id":cid,"requested_enabled":True,
                    "trading_enabled":False,"status":"PENDING_VERIFIED_LIVE_BRIDGE",
                    "message":"LIVE trading request saved. Real-money trading remains OFF until a verified LIVE order bridge, broker authorization, valid licensing and risk controls are active."})
            # The authenticated customer can REQUEST DEMO activation. Only the
            # independent broker worker may later acknowledge effective ON.
            # Neither this endpoint nor an administrator can manufacture a broker ACK.
            if state!="CONNECTED" or not verified or not binding:
                db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                           (user_id,cid,1,"DENIED_NOT_CONNECTED",now))
                return handler.reply(409,{"error":"MT5 is not connected; trading stays OFF."})
            db.execute("INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error) VALUES(?,1,0,?,'PENDING_NATIVE_V2_BROKER_ACK') ON CONFLICT(connection_id) DO UPDATE SET desired_enabled=1,effective_enabled=0,updated_at=excluded.updated_at,last_error='PENDING_NATIVE_V2_BROKER_ACK'",(cid,now))
            db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                       (user_id,cid,1,"CUSTOMER_REQUESTED_DEMO_ACTIVATION_PENDING_BROKER_ACK",now))
            return handler.reply(202,{"connection_id":cid,"requested_enabled":True,
                      "trading_enabled":False,"status":"PENDING_NATIVE_V2_EXECUTION_ACK",
                      "message":"Your DEMO trading request is recorded. Automatic orders remain OFF until independent broker and cutover checks acknowledge activation."})
        if environment=="LIVE":
            # This must work even while LIVE activation is pending, and
            # revokes both any future issuer intent and legacy control flags.
            db.execute('''INSERT INTO apex_live_trading_requests(connection_id,requested_enabled,updated_at,status)
              VALUES(?,0,?,'CUSTOMER_OFF')
              ON CONFLICT(connection_id) DO UPDATE SET
              requested_enabled=0,updated_at=excluded.updated_at,status='CUSTOMER_OFF' ''',(cid,now))
            db.execute('''INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error)
              VALUES(?,0,0,?,NULL)
              ON CONFLICT(connection_id) DO UPDATE SET
              desired_enabled=0,effective_enabled=0,updated_at=excluded.updated_at,last_error=NULL''',(cid,now))
            db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                       (user_id,cid,0,"LIVE_OFF_CONFIRMED_NO_NATIVE_ORDER_PERMISSION",now))
            return handler.reply(200,{"connection_id":cid,"requested_enabled":False,
                 "trading_enabled":False,"status":"LIVE_OFF","message":"LIVE trading request OFF. No new real-money order permission is enabled."})
        if effective:
            # Immediately revoke permission for all new orders: the APEX
            # dispatcher requires desired_enabled=1 AND effective_enabled=1.
            # The native account acknowledgement worker will confirm effective OFF.
            db.execute("""UPDATE apex_trade_controls SET desired_enabled=0,
                last_error='STOP_REQUESTED_AWAITING_NATIVE_ACK',updated_at=?
                WHERE connection_id=?""",(now,cid))
            db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                       (user_id,cid,0,"CUSTOMER_REQUESTED_STOP_PENDING_NATIVE_ACK",now))
            return handler.reply(202,{"connection_id":cid,"requested_enabled":False,
                "trading_enabled":True,"status":"STOP_PENDING_NATIVE_ACK",
                "message":"New entry requests denied immediately; native worker confirming OFF."})
        db.execute("INSERT INTO apex_trade_controls(connection_id,desired_enabled,effective_enabled,updated_at,last_error) VALUES(?,0,0,?,NULL) ON CONFLICT(connection_id) DO UPDATE SET desired_enabled=0,effective_enabled=0,updated_at=excluded.updated_at,last_error=NULL",(cid,now))
        db.execute("INSERT INTO apex_trade_control_audit(account_id,connection_id,requested_enabled,outcome,occurred_at) VALUES(?,?,?,?,?)",
                   (user_id,cid,0,"OFF_CONFIRMED_NO_ACTIVE_EXECUTION",now))
        return handler.reply(200,{"connection_id":cid,"trading_enabled":False,"status":"OFF"})
