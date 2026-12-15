#!/usr/bin/env python3
"""Read-only FP6364 LIVE deployment gate: no order writers, no CRM changes."""
import json,sqlite3,time,hashlib
from pathlib import Path
CID="774a1ee0f<num>efed3a<num>e10"
REF="<num>"
SERVER="FPMarketsSC-Live"
ROOT=Path("/var/lib/private/abutron-client-mt5-"+CID)
POLICY=Path("/etc/abutron/optionc-fp6364-live-equity-v1.json")
BRIDGE=Path("/usr/local/lib/abutron-fp6364-live-usd-3pct-recovered-20261113-v2/AbutronFPLiveOrderBridge6364.ex5")
HISTORY=Path("/usr/local/lib/abutron-fp6364-usd-readonly-history-20261113-v1/AbutronFPLiveHistory6364.ex5")
PINS={str(BRIDGE):"5d79d<num>fbbeb012b2b0a6e44250fc62f227e5219adaf1998c19779b4381",
      str(HISTORY):"054556756864bf26c8c52c08d653e8e9b850849ddbff49f9c63142e67e6f0683"}
def check():
    status={"schema":"abutron.fp6364.live_deployment_preflight.ro.v1",
            "checked_at_utc":time.strftime("%FT%TZ",time.gmtime()),
            "account":REF,"connection_id":CID,"native_order_send_attempted":False,
            "checks":{}}
    checks=status["checks"]
    with sqlite3.connect("file:/var/lib/apex-signup/accounts.sqlite3?mode=ro",uri=True) as db:
        row=db.execute("SELECT account_reference,environment,broker_server,status,worker_binding FROM apex_mt5_connections WHERE id=?",(CID,)).fetchone()
        controls=db.execute("SELECT desired_enabled,effective_enabled,last_error FROM apex_trade_controls WHERE connection_id=?",(CID,)).fetchone()
    checks["broker_connected"]=bool(row and row[:4]==(REF,"LIVE",SERVER,"CONNECTED"))
    checks["execution_switch_off"]=bool(controls and controls[:2]==(0,0))
    if controls:status["crm_error"]=controls[2]
    for path,expected in PINS.items():
        p=Path(path)
        checks["compiled_"+p.stem]=bool(p.is_file() and not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()==expected)
    try:
        policy=json.loads(POLICY.read_text())
        checks["authorized_policy"]=bool(policy.get("account_reference")==REF and
          policy.get("connection_id")==CID and policy.get("account_currency")=="USD" and
          policy.get("risk_per_trade_pct")==3 and policy.get("portfolio_risk_ceiling_pct")==20 and
          policy.get("execution_enabled") is False and policy.get("auto_scale_amount_with_equity") is True and
          policy.get("minimum_lot_override") is False)
    except (OSError,ValueError):checks["authorized_policy"]=False
    nonce=""
    try:
        heartbeat=ROOT/"worker-health.json"
        data=json.loads(heartbeat.read_text())
        checks["native_feed_fresh"]=bool(
            data.get("status")=="CONNECTED" and data.get("heartbeat_fresh") is True and
            data.get("server")==SERVER and data.get("mode")=="LIVE" and
            0<=time.time()-heartbeat.stat().st_mtime<10)
        nonce=data.get("nonce","")
        if not (len(nonce)==32 and all(c in "0123456789abcdef" for c in nonce)):nonce=""
    except (OSError,ValueError):checks["native_feed_fresh"]=False
    profile=ROOT/"terminal/MQL5/Profiles/Charts/Default"
    chart=profile/"chart02.chr"
    ro=profile/"chart03.chr"
    try:
        txt=chart.read_text(encoding="utf-16")
        checks["account_bound_ea_attached_off"]=bool(txt.count("name=AbutronFPLiveOrderBridge6364")==1 and
            txt.count("EnableNativeLiveOrders=false")==1 and txt.count("AdaptiveV2ReconcilerApproved=false")==1)
    except (OSError,UnicodeError):checks["account_bound_ea_attached_off"]=False
    try:
        txt=ro.read_text(encoding="utf-16")
        checks["native_history_attached"]=bool(txt.count("AbutronFPLiveHistory6364.ex5")==1 and "<expert>" not in txt)
    except (OSError,UnicodeError):checks["native_history_attached"]=False
    f=ROOT/"terminal/MQL5/Files"
    hp=f/("ABUTRON_FP_ACCOUNT_HISTORY_V1_"+nonce+".txt")
    checks["native_history_current"]=False
    if nonce and hp.is_file() and not hp.is_symlink() and 0<=time.time()-hp.stat().st_mtime<45:
        try:
            lines=hp.read_text(encoding="utf-8-sig").splitlines()
            checks["native_history_current"]=bool(len(lines)>=20 and
                lines[:2]==["ABUTRON_FP_ACCOUNT_HISTORY_V1",nonce] and
                lines[3:6]==[SERVER,REF,"LIVE"] and lines[8]=="USD" and
                lines[19]=="BROKER_NATIVE_NO_ORDER_FUNCTIONS" and
                lines[-1].startswith("END\t"))
        except (OSError,UnicodeError):pass
    # Worker renames prior terminal and rebuilds stock template at each launch.
    # It restores the native feed through [StartUp] but does not restore this
    # account's separate LIVE order EA or its saved orders-OFF chart profile.
    # The current GUI attachment is real, yet it does not survive a rebuild.
    checks["live_order_bridge_restart_restoration_verified"]=False
    checks["owner_portfolio_risk_independently_reconciled"]=False # Not implemented; never infer exposure from no-history.
    checks["margin_and_min_volume_broker_verified"]=False # Must come from live-native OrderCalcMargin/OrderCalcProfit.
    checks["account_bound_dispatcher_and_broker_ack_verified"]=False # No writer/ack service yet.
    missing=[k for k,v in checks.items() if not v]
    status["deployment_ready"]=not missing
    status["required_before_live_orders"]=missing
    status["decision"]="HOLD" if missing else "PREFLIGHT_CANDIDATE_ONLY"
    return status
if __name__=="__main__":
    print(json.dumps(check(),sort_keys=True,indent=2))
