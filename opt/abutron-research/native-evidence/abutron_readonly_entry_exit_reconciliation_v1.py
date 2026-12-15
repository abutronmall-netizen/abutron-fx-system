#!/usr/bin/env python3
"""ABUTRON 6207 broker entry/exit evidence reconciliation. READ ONLY. No terminal IPC."""
from __future__ import annotations
import datetime as dt
import json
import math
import os
import sqlite3
import tempfile
import time
from pathlib import Path

NATIVE=Path("/var/lib/abutron-native-quote-cost/authenticated-mt5-evidence.sqlite3")
ARCHIVE=Path("/var/lib/abutron-native-quote-cost/latest.json")
LEDGER=Path("/var/lib/apex-client-feed/execution-ledger.sqlite3")
HISTORY=Path("/var/lib/apex-broker-deal-evidence/verified_trades.sqlite3")
HISTORY_STATUS=Path("/var/lib/apex-broker-deal-evidence/latest.json")
OUTPUT=Path("/var/lib/abutron-native-quote-cost/reconciliation-latest.json")
UTC=dt.timezone.utc

def read_json(path:Path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>500000:
        raise ValueError("SOURCE_JSON_INVALID_"+path.name)
    return json.loads(path.read_text())

def readonly(path:Path):
    if path.is_symlink() or not path.is_file():raise ValueError("SOURCE_DB_NOT_REGULAR_"+path.name)
    c=sqlite3.connect("file:"+str(path)+"?mode=ro",uri=True,timeout=8)
    c.execute("pragma query_only=ON")
    if c.execute("pragma quick_check").fetchone()[0]!="ok":
        c.close();raise ValueError("READONLY_DB_INTEGRITY_"+path.name)
    return c

def classify(native_rows, attempts, broker_closed):
    result=[]
    for (key,order,deal,sym,side,slip,commission) in native_rows:
        entry={"signal_key_prefix":key[:12],"symbol":sym,"side":side,"broker_order":order,
          "broker_entry_deal":deal,"observed_adverse_slippage_bps":slip,
          "entry_commission_usd":commission,"broker_exit_cost_and_net_verified":False}
        row=attempts.get(key)
        if row is None:
            entry["state"]="ENTRY_AUDIT_HAS_NO_EXECUTION_LEDGER_LINK";result.append(entry);continue
        state,ord2,deal2,pos,sym2,side2=row
        if order!=ord2 or deal!=deal2 or sym!=sym2 or side!=side2 or not pos:
            entry["state"]="LEDGER_AND_NATIVE_ENTRY_IDENTITY_MISMATCH";result.append(entry);continue
        entry["broker_position"]=pos
        broker=broker_closed.get(key)
        if state=="CLOSED_RECONCILED":
            if broker is None:
                entry["state"]="CLOSED_IN_EXECUTION_LEDGER_BUT_NO_FRESH_BROKER_EXIT_EXPORT"
            else:
                bpos,bentry,bsym,bside,bnet,exported=broker
                if pos!=bpos or deal!=bentry or sym!=bsym or side!=bside:
                    entry["state"]="BROKER_CLOSED_EXPORT_IDENTITY_MISMATCH"
                else:
                    entry["state"]="CLOSED_AND_BROKER_TRADE_DEALS_MATCHED"
                    entry["broker_exit_cost_and_net_verified"]=True
                    entry["broker_trade_deal_net_usd"]=bnet
                    entry["broker_export_utc"]=dt.datetime.fromtimestamp(exported,UTC).isoformat()
        elif state=="OPEN_PROTECTED":
            entry["state"]="ENTRY_VERIFIED_POSITION_OPEN_PROTECTED_NO_EXIT_YET"
        else:
            entry["state"]="UNEXPECTED_EXECUTION_LEDGER_STATE_"+state
        result.append(entry)
    return result

def save(obj):
    OUTPUT.parent.mkdir(parents=True,exist_ok=True)
    if OUTPUT.is_symlink():raise ValueError("RECONCILIATION_OUTPUT_IS_SYMLINK")
    fd,tmp=tempfile.mkstemp(prefix=".native-broker-reconcile-",dir=str(OUTPUT.parent))
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(obj,f,indent=2,sort_keys=True,allow_nan=False)
            f.write("\n");f.flush();os.fsync(f.fileno())
        os.chmod(tmp,0o640)
        os.replace(tmp,OUTPUT)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def run():
    now=time.time()
    archived=read_json(ARCHIVE)
    hstat=read_json(HISTORY_STATUS)
    qtime=dt.datetime.fromisoformat(archived["checked_at_utc"].replace("Z","+00:00")).timestamp()
    if not (archived.get("account_suffix")=="6207" and archived.get("orders_submitted")==0
            and archived.get("execution_authority") is False
            and archived.get("db_quick_check")=="ok" and 0<=now-qtime<=360):
        raise ValueError("AUTHENTICATED_NATIVE_ARCHIVE_NOT_FRESH_READONLY")
    with readonly(NATIVE) as n, readonly(LEDGER) as l, readonly(HISTORY) as h:
        native_rows=n.execute("""SELECT signal_key,broker_order,broker_deal,symbol,side,
            adverse_slippage_bps,entry_commission_usd FROM verified_entry_fills
            ORDER BY signal_key""").fetchall()
        attempts={r[0]:r[1:] for r in l.execute("""SELECT signal_key,state,broker_order,broker_deal,
             broker_position,symbol,side FROM attempts WHERE broker='Deriv' AND environment='DEMO'""")}
        history={r[0]:r[1:] for r in h.execute("""SELECT signal_key,broker_position,entry_deal,
             symbol,side,deal_component_net_usd,source_session_exported_at
             FROM broker_closed_trades WHERE account_suffix='6207'""")}
        historical_counts=h.execute("""SELECT account_suffix,count(*),round(sum(deal_component_net_usd),2),
           max(source_session_exported_at) FROM broker_closed_trades GROUP BY account_suffix""").fetchall()
        ledger_total=l.execute("SELECT state,count(*) FROM attempts GROUP BY state").fetchall()
        quote_count=n.execute("SELECT count(*) FROM native_sampled_quotes").fetchone()[0]
        fill_count=n.execute("SELECT count(*) FROM verified_entry_fills").fetchone()[0]
    # Current broker-native history is distinct from the historical legacy
    # entry/exit SQLite evidence. Never attribute old fills to new APEX V4.
    fullrange_path=Path("/var/lib/abutron-v4-broker-crm-supervisor-6207/deriv-6207-native-fullrange-history.json")
    fullrange_summary=None
    try:
        current=read_json(fullrange_path)
        verified=dt.datetime.fromisoformat(current["verified_utc"].replace("Z","+00:00")).timestamp()
        if (current.get("schema")=="abutron.deriv6207.full_range_native_history_funding.readonly.v1"
                and current.get("account_suffix")=="6207"
                and current.get("crm_connection_id")=="d6fc2524ec373b8d1bc278a8be3ec635"
                and current.get("full_range_cashflow_to_broker_balance_reconciled") is True
                and current.get("orders_submitted")==0
                and 0<=now-verified<=180):
            fullrange_summary={
                "verified_utc":current["verified_utc"],
                "native_matched_closed_positions":current["native_matched_closed_positions"],
                "native_open_positions":current["native_open_positions"],
                "native_cumulative_trade_cashflow_usd":current["native_trade_net_cashflow_usd"],
                "native_cash_balance_usd":current["current_native_broker_balance_usd"],
                "historical_and_current_trades_not_attributed_to_this_patch":True,
            }
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        pass
    rows=classify(native_rows,attempts,history)
    states={s:sum(r["state"]==s for r in rows) for s in sorted({x["state"] for x in rows})}
    account_history_state=next((a for a in hstat.get("accounts",[]) if a.get("account_suffix")=="6207"),{})
    out={"schema":"abutron.6207.readonly_entry_exit_reconciliation.v1",
         "checked_at_utc":dt.datetime.now(UTC).isoformat(),
         "status":"CLOSED_BROKER_EXIT_EVIDENCE_MISSING" if states.get("CLOSED_IN_EXECUTION_LEDGER_BUT_NO_FRESH_BROKER_EXIT_EXPORT",0) else "NO_UNMATCHED_CLOSED_NATIVE_ENTRIES",
         "account_suffix":"6207","account_environment":"Deriv DEMO",
         "native_sampled_quotes":quote_count,"native_verified_entry_fills":fill_count,
         "broker_entry_exit_reconciliation":rows,"broker_entry_reconciliation_by_state":states,
         "execution_ledger_states":dict(ledger_total),
         "historical_broker_covered_accounts":[{"account_suffix":s,"historical_positions":n,
             "historical_deal_component_net_usd":v,
             "latest_historical_export_utc":dt.datetime.fromtimestamp(t,UTC).isoformat() if t else None}
             for s,n,v,t in historical_counts],
         "account_6207_native_deal_export_now":account_history_state.get("status"),
         "historical_broker_closed_positions_total":sum(r[1] for r in historical_counts),
         "historical_broker_trade_deal_component_net_usd":round(sum(r[2] or 0 for r in historical_counts),2),
         "historical_pnl_is_not_live_pnl":True,
         "entry_only_fills_are_not_complete_roundtrip_trades":True,
         "native_history_export_cannot_be_synthesized_from_execution_ledger":True,
         "current_native_broker_history_independent":fullrange_summary,
         "orders_sent":0,"terminal_ipc_calls":0,"mt5_terminal_changed":False,
         "ea_changed":False,"router_changed":False,"account_or_risk_changed":False,
         "promotion_or_execution_authority":False}
    save(out)
    print("NATIVE_RECONCILIATION",states,"historic_closed",out["historical_broker_closed_positions_total"],
          "historical_net",out["historical_broker_trade_deal_component_net_usd"],"orders",0)
    return out

def selftest():
    k="a"*64
    x=(k,11,22,"Volatility 50 Index.0","SELL",-0.3,-0.5)
    a={k:("CLOSED_RECONCILED",11,22,33,"Volatility 50 Index.0","SELL")}
    assert classify([x],a,{})[0]["state"]=="CLOSED_IN_EXECUTION_LEDGER_BUT_NO_FRESH_BROKER_EXIT_EXPORT"
    y={k:(33,22,"Volatility 50 Index.0","SELL",4.2,1700000000)}
    assert classify([x],a,y)[0]["broker_trade_deal_net_usd"]==4.2
    assert classify([x],a,{k:(99,22,"Volatility 50 Index.0","SELL",4.2,1700000000)})[0]["state"]=="BROKER_CLOSED_EXPORT_IDENTITY_MISMATCH"
    a[k]=("OPEN_PROTECTED",11,22,33,"Volatility 50 Index.0","SELL")
    assert classify([x],a,{})[0]["state"]=="ENTRY_VERIFIED_POSITION_OPEN_PROTECTED_NO_EXIT_YET"
    print("RECONCILIATION_SELFTEST_PASS strict_keys_and_ids no_fake_exit_pnl")

if __name__=="__main__":
    import sys
    selftest() if "--self-test" in sys.argv else run()
