#!/usr/bin/env python3
"""LIVE FP <num> read-only owner-risk and broker-history evidence guard.

Never sends or authorizes orders, never edits CRM/MT5, and NEVER substitutes a
disconnected linked LIVE account with a zero-exposure assumption.
"""
from __future__ import annotations
from decimal import Decimal,InvalidOperation
from pathlib import Path
import importlib.util,json,sqlite3,time,hashlib

CID="774a1ee0f<num>efed3a<num>e10"
LOGIN="<num>"
SERVER="FPMarketsSC-Live"
DB=Path("/var/lib/apex-signup/accounts.sqlite3")
POLICY=Path("/etc/abutron/optionc-fp6364-live-equity-v1.json")
HISTORY=Path("/opt/apex-client-mt5/fpmarkets-history/fp_live_6364_native_history_ro.py")

def demand(test,code):
    if not test:raise ValueError(code)

def dec(value):
    try:v=Decimal(str(value))
    except (ValueError,InvalidOperation,TypeError):raise ValueError("NOT_A_VALID_CASH_AMOUNT")
    demand(v.is_finite(),"NONFINITE_CASH")
    return v

def budget(equity):
    e=dec(equity)
    demand(e>0,"EQUITY_MUST_BE_POSITIVE")
    risk=e*Decimal("0.03")
    owner_max=e*Decimal("0.20")
    # 15% of the approved budget reserved for commission/spread/slippage.
    return {"equity_usd":str(e),"risk_per_trade_max_usd":str(risk),
            "owner_portfolio_ceiling_usd":str(owner_max),
            "initial_protective_stop_budget_usd":str(risk*Decimal("0.85")),
            "risk_per_trade_pct":"3.00","owner_portfolio_ceiling_pct":"20.00"}

def evidence(snapshot,linked_live_accounts):
    """Pure evaluation; source authentication occurs in collect()."""
    blockers=[]
    if not isinstance(linked_live_accounts,list) or not linked_live_accounts:
        blockers.append("OWNER_LIVE_ROSTER_MISSING")
    else:
        own=[a for a in linked_live_accounts if a.get("connection_id")==CID]
        if len(own)!=1 or own[0].get("status")!="CONNECTED":
            blockers.append("LIVE_ACCOUNT_OWNER_MEMBERSHIP_UNVERIFIED")
        for a in linked_live_accounts:
            if a.get("connection_id")!=CID:
                # Every linked LIVE account (even DISCONNECTED) might still have
                # positions at the broker; disconnected does NOT mean flat.
                blockers.append("ADDITIONAL_LINKED_LIVE_ACCOUNT_EXPOSURE_UNVERIFIED")
    risk=None
    if snapshot is None:
        blockers.append("CURRENT_NATIVE_LIVE_POSITION_HISTORY_MISSING")
    else:
        demand(isinstance(snapshot,dict),"MALFORMED_NATIVE_HISTORY")
        demand(snapshot.get("schema")=="abutron.fp6364.live_history.readonly.v1" and
               snapshot.get("status")=="BROKER_HISTORY_VERIFIED" and
               snapshot.get("account")==LOGIN and snapshot.get("currency")=="USD",
               "ACCOUNT_BOUND_BROKER_HISTORY_NOT_VERIFIED")
        risk=budget(snapshot.get("equity_usd"))
        positions=snapshot.get("open_positions");pending=snapshot.get("pending_orders")
        demand(isinstance(positions,list) and isinstance(pending,list),"NATIVE_POSITION_COUNTS_MISSING")
        if positions:
            blockers.append("POSITION_USD_STOP_RISK_UNVERIFIED_BROKER_NATIVE_ORDERCALCPROFIT")
        if pending:
            blockers.append("PENDING_ORDER_RISK_UNVERIFIED")
    blockers.extend(["BROKER_MINIMUM_LOT_MARGIN_COST_NATIVE_PROOF_MISSING",
                     "BROKER_ORDER_RECONCILIATION_AND_ACTIVATION_MISSING"])
    return {"schema":"abutron.fp6364.owner_risk.readonly.v1",
            "account_masked":"****6364","account_currency":"USD",
            "equity_based_budget":risk,
            "linked_live_accounts":len(linked_live_accounts) if isinstance(linked_live_accounts,list) else None,
            "native_history_verified":snapshot is not None,
            "owner_portfolio_exposure_certified":False,
            "can_execute_orders":False,
            "native_orders_submitted_by_guard":0,
            "status":"HOLD","blockers":sorted(set(blockers))}

def collect():
    config=json.loads(POLICY.read_text())
    demand(config.get("connection_id")==CID and config.get("account_reference")==LOGIN
           and config.get("broker_server")==SERVER
           and config.get("account_currency")=="USD"
           and config.get("environment")=="LIVE"
           and config.get("risk_per_trade_pct")==3.0
           and config.get("portfolio_risk_ceiling_pct")==20
           and config.get("execution_enabled") is False
           and config.get("minimum_lot_override") is False
           and config.get("auto_scale_amount_with_equity") is True,"APPROVED_3PCT_POLICY_MISSING")
    with sqlite3.connect("file:"+str(DB)+"?mode=ro",uri=True,timeout=6) as conn:
        conn.execute("PRAGMA query_only=ON")
        row=conn.execute("SELECT account_id,account_reference,environment,broker_server,status FROM apex_mt5_connections WHERE id=?",(CID,)).fetchone()
        demand(row is not None and row[1:]==(LOGIN,"LIVE",SERVER,"CONNECTED"),"LIVE_ACCOUNT_NOT_CONNECTED")
        controls=conn.execute("SELECT desired_enabled,effective_enabled FROM apex_trade_controls WHERE connection_id=?",(CID,)).fetchone()
        demand(controls is not None and controls[1]==0,"LIVE_EXECUTION_SWITCH_UNEXPECTEDLY_ON")
        group=conn.execute("SELECT id,status FROM apex_mt5_connections WHERE account_id=? AND environment='LIVE' ORDER BY id",(row[0],)).fetchall()
    linked=[{"connection_id":i,"status":status} for i,status in group]
    module=importlib.util.spec_from_file_location("fp6364_readonly_native_history",str(HISTORY))
    demand(module is not None and module.loader is not None,"NATIVE_HISTORY_PARSER_MISSING")
    mod=importlib.util.module_from_spec(module)
    module.loader.exec_module(mod)
    native_error=None
    try:
        snapshot=mod.current()
    except (OSError,ValueError,OverflowError,IndexError,UnicodeError,sqlite3.Error) as exc:
        snapshot=None;native_error=(type(exc).__name__+":"+str(exc))[:180]
    result=evidence(snapshot,linked)
    result["checked_utc"]=time.strftime("%FT%TZ",time.gmtime())
    result["native_history_error"]=native_error
    result["linked_live_account_statuses"]=[{"id_suffix":a["connection_id"][-6:],"status":a["status"]} for a in linked]
    return result

def self_test():
    own=[{"connection_id":CID,"status":"CONNECTED"}]
    sample={"schema":"abutron.fp6364.live_history.readonly.v1",
            "status":"BROKER_HISTORY_VERIFIED","account":LOGIN,"currency":"USD",
            "equity_usd":11.76,"open_positions":[],"pending_orders":[]}
    tests=[]
    def check(label,condition):
        tests.append(label);demand(condition,"TEST_FAILED_"+label)
    d=evidence(None,own)
    check("NO_NATIVE_HISTORY_HOLDS",not d["native_history_verified"] and "CURRENT_NATIVE_LIVE_POSITION_HISTORY_MISSING" in d["blockers"])
    d=evidence(sample,own)
    check("SINGLE_FLAT_HISTORY_STILL_NOT_EXECUTION_READY",d["status"]=="HOLD" and not d["can_execute_orders"])
    check("THREE_PERCENT_EQUITY_BUDGET",d["equity_based_budget"]["risk_per_trade_max_usd"]=="0.3528")
    check("TWENTY_PERCENT_PORTFOLIO_CEILING",dec(d["equity_based_budget"]["owner_portfolio_ceiling_usd"])==Decimal("2.352"))
    check("STOP_COST_RESERVE",dec(d["equity_based_budget"]["initial_protective_stop_budget_usd"])==Decimal("0.29988"))
    other=own+[{"connection_id":"38f731a629055234670f5a86f5409eba","status":"DISCONNECTED"}]
    d=evidence(sample,other)
    check("DISCONNECTED_LIVE_OWNER_ACCOUNT_NOT_ZERO", "ADDITIONAL_LINKED_LIVE_ACCOUNT_EXPOSURE_UNVERIFIED" in d["blockers"])
    d=evidence({**sample,"open_positions":[{"ticket":"1","stop_loss":1.1000}]},own)
    check("OPEN_POSITION_REQUIRES_NATIVE_STOP_RISK","POSITION_USD_STOP_RISK_UNVERIFIED_BROKER_NATIVE_ORDERCALCPROFIT" in d["blockers"])
    d=evidence({**sample,"pending_orders":[{"ticket":"5"}]},own)
    check("PENDING_ORDER_REQUIRES_PROOF","PENDING_ORDER_RISK_UNVERIFIED" in d["blockers"])
    d=evidence(sample,[{"connection_id":CID,"status":"ERROR"}])
    check("CONNECTION_ERROR_IS_NOT_CURRENT","LIVE_ACCOUNT_OWNER_MEMBERSHIP_UNVERIFIED" in d["blockers"])
    check("EQUITY_GROWTH_SCALES_BUDGET",budget(100)["risk_per_trade_max_usd"]=="3.00")
    check("EQUITY_LOSS_SCALES_DOWN",budget(5)["risk_per_trade_max_usd"]=="0.15")
    try:budget("NaN")
    except ValueError:check("NONFINITE_REJECTED",True)
    else:raise AssertionError("NONFINITE_ACCEPTED")
    try:evidence({**sample,"account":"<num>"},own)
    except ValueError:check("OTHER_BROKER_ACCOUNT_REJECTED",True)
    else:raise AssertionError("WRONG_ACCOUNT_ACCEPTED")
    return len(tests)

if __name__=="__main__":
    print("RISK_GUARD_UNIT_TESTS_PASS",self_test())
    print(json.dumps(collect(),sort_keys=True,indent=2))
