#!/usr/bin/env python3
"""FP Markets LIVE <num> equity-proportional Option C risk preflight (NO ORDER APIS).

This is a pure Decimal budget/proof calculator, not an execution service.
Only a future account-bound broker-native EA could validate current equity,
contract min lot, OrderCalcProfit, margin, SL/TP and perform execution.
"""
from decimal import Decimal, InvalidOperation
from pathlib import Path
import json,sys

CONNECTION_ID="774a1ee0f<num>efed3a<num>e10"
LOGIN="<num>"
SERVER="FPMarketsSC-Live"
PER_TRADE_FRACTION=Decimal("0.03")
OWNER_PORTFOLIO_FRACTION=Decimal("0.20")
STOP_CASH_RESERVE_FRACTION=Decimal("0.85")

def d(x):
    try:
        z=Decimal(str(x))
    except (ValueError,TypeError,InvalidOperation):
        raise ValueError("INVALID_DECIMAL")
    if not z.is_finite():raise ValueError("NONFINITE_DECIMAL")
    return z

def allowance(*,equity_usd,owner_equity_usd=None,owner_verified_stop_risk_usd=None,
              broker_min_lot_stop_risk_usd=None):
    """Return a proof/budget; unknown owner exposure is never treated as zero."""
    equity=d(equity_usd)
    if equity<=0:raise ValueError("EQUITY_NOT_POSITIVE")
    allowed=equity*PER_TRADE_FRACTION
    result={"schema":"abutron.fp6364.equity_sizing.readonly.v1",
       "account_reference":LOGIN,"connection_id":CONNECTION_ID,"server":SERVER,
       "account_currency":"USD","execution_enabled":False,
       "equity_usd":str(equity),"per_trade_risk_pct":"3.00",
       "per_trade_max_usd":str(allowed),
       "portfolio_risk_ceiling_pct":"20",
       "native_ordercalcprofit_required":True,
       "minimum_lot_override":False}
    if owner_equity_usd is None or owner_verified_stop_risk_usd is None:
        result.update({"decision":"HOLD","reason":"OWNER_NATIVE_RISK_EVIDENCE_REQUIRED"})
        return result
    oe=d(owner_equity_usd);used=d(owner_verified_stop_risk_usd)
    if oe<=0 or used<0:raise ValueError("OWNER_EQUITY_OR_RISK_INVALID")
    headroom=max(Decimal(0),oe*OWNER_PORTFOLIO_FRACTION-used)
    total=min(allowed,headroom)
    stop_budget=total*STOP_CASH_RESERVE_FRACTION
    result.update({"owner_portfolio_headroom_usd":str(headroom),
                   "max_risk_with_portfolio_cap_usd":str(total),
                   "max_stop_loss_risk_usd":str(stop_budget)})
    if total<=0:
        result.update({"decision":"SKIP","reason":"PORTFOLIO_RISK_CEILING_REACHED"})
        return result
    if broker_min_lot_stop_risk_usd is None:
        result.update({"decision":"HOLD","reason":"BROKER_NATIVE_MIN_LOT_STOP_RISK_REQUIRED"})
        return result
    minrisk=d(broker_min_lot_stop_risk_usd)
    if minrisk<=0:raise ValueError("MIN_LOT_RISK_NOT_POSITIVE")
    if minrisk>stop_budget:
        result.update({"decision":"SKIP","reason":"BROKER_MINIMUM_LOT_EXCEEDS_RISK_BUDGET",
                       "broker_min_lot_stop_risk_usd":str(minrisk)})
        return result
    result.update({"decision":"ELIGIBLE_FOR_FURTHER_BROKER_CHECKS",
                   "reason":"MARGIN_PRICE_STOP_TP_AND_ACTIVATION_NOT_YET_PROVEN",
                   "broker_min_lot_stop_risk_usd":str(minrisk)})
    return result

def self_test():
    assert allowance(equity_usd="11.76")["per_trade_max_usd"]=="0.3528"
    assert allowance(equity_usd="100")["per_trade_max_usd"]=="3.00"
    assert allowance(equity_usd="300")["per_trade_max_usd"]=="9.00"
    assert allowance(equity_usd="11.76")["decision"]=="HOLD"
    assert allowance(equity_usd="11.76",owner_equity_usd="11.76",
                      owner_verified_stop_risk_usd="0",broker_min_lot_stop_risk_usd="0.30")["decision"]=="SKIP"
    assert allowance(equity_usd="300",owner_equity_usd="300",
                      owner_verified_stop_risk_usd="0",broker_min_lot_stop_risk_usd="0.16")["decision"]=="ELIGIBLE_FOR_FURTHER_BROKER_CHECKS"
    assert allowance(equity_usd="300",owner_equity_usd="300",
                      owner_verified_stop_risk_usd="60",broker_min_lot_stop_risk_usd="0.16")["decision"]=="SKIP"
    assert allowance(equity_usd="300",owner_equity_usd="300",
                      owner_verified_stop_risk_usd="0")["decision"]=="HOLD"
    try:
        allowance(equity_usd="NaN")
    except ValueError:pass
    else:raise AssertionError("NONFINITE_NOT_REJECTED")
    assert allowance(equity_usd="11.76",owner_equity_usd="11.76",
                      owner_verified_stop_risk_usd="0",broker_min_lot_stop_risk_usd="0.29")["decision"]=="ELIGIBLE_FOR_FURTHER_BROKER_CHECKS"
    assert d(allowance(equity_usd="11.76",owner_equity_usd="11.76",
                      owner_verified_stop_risk_usd="0")["max_stop_loss_risk_usd"])==Decimal("0.29988")
    assert allowance(equity_usd="11.76",owner_equity_usd="11.76",
                      owner_verified_stop_risk_usd="2.352",broker_min_lot_stop_risk_usd="0.01")["decision"]=="SKIP"
    assert allowance(equity_usd="5",owner_equity_usd="5",
                      owner_verified_stop_risk_usd="0",broker_min_lot_stop_risk_usd="0.13")["decision"]=="SKIP"
    return "13/13 equity-risk tests passed; no orders submitted"

if __name__=="__main__":
    print(self_test())
    print(json.dumps(allowance(equity_usd="11.76"),sort_keys=True))
