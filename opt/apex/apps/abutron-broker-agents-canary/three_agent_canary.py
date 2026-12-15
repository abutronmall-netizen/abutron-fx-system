#!/usr/bin/env python3
"""ABUTRON APEX isolated Qwen3 broker-only multi-agent RESEARCH CANARY.
READ ONLY: consumes two current APEX broker snapshots; uses local Ollama.
Never imports a router/executor; never writes order, signal, or permission files.
Research consensus is NOT a live veto, execution permission or trading advice.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.request

sys.path[:0]=["/opt/apex/runtime","/opt/apex-client-mt5"]
import apex_fast_scanner as fast
import abutron_selective_tradingagents_v1 as validate

MARKET=Path("/var/lib/apex/operator-live/native-market.json")
SCANNER=Path("/var/lib/apex/operator-live/native-scanner.json")
MODEL="qwen3:4b-instruct"
OLLAMA="http://127.0.0.1:11434/api/chat"
ROLES={
 "technical":"Check multi-timeframe EMA9/EMA21 trend and RSI alignment. Do not invent data.",
 "regime":"Check multi-timeframe UP/DOWN/MIXED context and ATR-supported coherence. Do not invent data.",
 "risk":"Check conflicting indicators and uncertain entry conditions. No trade permissions or position sizing.",
}
COMMON=("Independent ABUTRON APEX broker-only research analyst. Use ONLY the authenticated "
        "numerical broker indicators in the user JSON. No news, external prices, new indicators, "
        "SMC/ICT veto, fabricated evidence, trading tools or trade submissions. "
        "Respond EXACTLY one uppercase word: BUY, SELL, or HOLD. "
        "If evidence is weak or contradictory, HOLD.")
def stamp(x):
    v=dt.datetime.fromisoformat(str(x).replace("Z","+00:00"))
    if v.tzinfo is None: raise ValueError("UNTRUSTED_TIMESTAMP")
    return v.timestamp()

def parse(s):
    s=str(s).strip().upper()
    return s if re.fullmatch(r"BUY|SELL|HOLD",s) else "HOLD"

def read(path):
    if not path.is_file() or path.stat().st_size>7_000_000:raise ValueError("MISSING_OR_LARGE_INPUT")
    return json.loads(path.read_text(encoding="utf-8"))

def broker_candidate():
    m=read(MARKET);s=read(SCANNER);now=time.time()
    if m.get("schema")!="apex.mt5.market.v1" or m.get("source")!="Deriv DEMO MT5":
        raise ValueError("UNAUTHENTICATED_MARKET_SOURCE")
    if s.get("schema")!="apex.scanner.shadow.v1" or s.get("source")!="Deriv DEMO MT5":
        raise ValueError("UNAUTHENTICATED_SCANNER_SOURCE")
    if s.get("orders_enabled") is not False or s.get("symbol_count")!=13:
        raise ValueError("SCANNER_SAFETY_PROVENANCE")
    if not all(0<=now-stamp(k.get("generated_at_utc"))<=120 for k in (m,s)):
        raise ValueError("STALE_MARKET_OR_SCANNER")
    if len(s.get("instruments",[]))!=13 or len(m.get("data",{}))!=13:
        raise ValueError("INCOMPLETE_MARKET_COVERAGE")
    for c in s["instruments"]:
        symbol=c.get("symbol")
        if symbol not in fast.EXPECTED:raise ValueError("UNKNOWN_NATIVE_SYMBOL")
        if c.get("proposal") not in ("BUY","SELL"):continue
        bar=c.get("last_closed_m5")
        if bar!=m["data"][symbol]["M5"][-1]["time"]:
            raise ValueError("M5_SCANNER_BROKER_MISMATCH")
        indicators={tf:fast.frame_state(m["data"][symbol][tf]) for tf in validate.FRAMES}
        payload,digest=validate.validate_evidence("Deriv DEMO MT5",symbol,bar,c["proposal"],indicators)
        return payload,digest
    return None,None

def one_agent(role,description,payload,timeout):
    messages=[
      {"role":"system","content":COMMON+" Your assigned role: "+role+". "+description},
      {"role":"user","content":json.dumps(payload,sort_keys=True,separators=(",",":"))}]
    req={"model":MODEL,"messages":messages,"stream":False,
         "options":{"temperature":0,"num_predict":16,"num_ctx":2048},
         "keep_alive":"30s"}
    http=urllib.request.Request(OLLAMA,data=json.dumps(req).encode("utf-8"),
             headers={"Content-Type":"application/json"},method="POST")
    started=time.monotonic()
    with urllib.request.urlopen(http,timeout=timeout) as response:
        result=json.load(response)
    raw=result.get("message",{}).get("content","")
    direction=parse(raw)
    return {"role":role,"direction":direction,"valid_response":str(raw).strip().upper()==direction,
            "latency_s":round(time.monotonic()-started,3)}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--inference-self-test",action="store_true")
    p.add_argument("--max-wall",type=int,default=90)
    args=p.parse_args()
    if args.self_test:
        assert parse(" BUY ")=="BUY"
        assert parse("BUY SELL")=="HOLD"
        assert parse("HOLD")=="HOLD"
        assert OLLAMA.startswith("http://127.0.0.1:")
        print(json.dumps({"status":"SELF_TEST_PASS","broker_only":True,
              "order_execution_modified":False,"live_veto":False}))
        return
    if args.inference_self_test:
        # Negative-control inference: there is NO broker candle or trade signal.
        # All three local Qwen research roles must respond HOLD.
        data={"test":"NO_AUTHENTICATED_BROKER_EVIDENCE","scanner_proposal":"HOLD"}
        checks=[]
        for role,description in ROLES.items():
            checks.append(one_agent(role,description,data,40))
        passed=len(checks)==3 and all(x.get("direction")=="HOLD" and x.get("valid_response") for x in checks)
        print(json.dumps({"status":"THREE_AGENT_NEGATIVE_CONTROL_PASS" if passed else "THREE_AGENT_NEGATIVE_CONTROL_FAIL",
              "results":checks,"execution_authorized":False,"orders_submitted":0,
              "order_execution_modified":False,"live_veto":False}),flush=True)
        if not passed:raise SystemExit(1)
        return
    if not 15<=args.max_wall<=120:raise ValueError("BAD_MAX_WALL")
    started=time.monotonic()
    report={"schema":"abutron.apex.broker_agents.canary.v1",
            "model":MODEL,"roles":list(ROLES),"broker_only":True,"mode":"RESEARCH_ONLY",
            "execution_authorized":False,"order_execution_modified":False,
            "live_veto":False,"orders_submitted":0,
            "checked_at_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
    try:
        payload,digest=broker_candidate()
        if payload is None:
            report.update(status="NO_FRESH_SCANNER_SETUP",research_consensus="HOLD",results=[])
        else:
            report.update(source=payload["broker"],symbol=payload["symbol"],
                         scanner_proposal=payload["scanner_proposal"],evidence_sha256=digest)
            results=[]
            for role,description in ROLES.items():
                remaining=args.max_wall-(time.monotonic()-started)
                if remaining<10:
                    results.append({"role":role,"direction":"HOLD","error":"TIME_BUDGET_EXCEEDED"})
                    break
                try: results.append(one_agent(role,description,payload,min(45,int(remaining))))
                except Exception as ex:
                    results.append({"role":role,"direction":"HOLD","error_type":type(ex).__name__})
                    break
            proposal=payload["scanner_proposal"]
            consensus=proposal if len(results)==len(ROLES) and all(
                   x.get("direction")==proposal and x.get("valid_response") for x in results) else "HOLD"
            report.update(status="RESEARCH_COMPLETED",research_consensus=consensus,results=results)
    except Exception as ex:
        report.update(status="EVIDENCE_REJECTED",error_type=type(ex).__name__,
                      error_code=str(ex)[:120],research_consensus="HOLD",results=[])
    report["elapsed_s"]=round(time.monotonic()-started,3)
    print(json.dumps(report,sort_keys=True),flush=True)

if __name__=="__main__":
    main()
