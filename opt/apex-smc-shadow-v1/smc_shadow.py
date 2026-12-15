#!/usr/bin/env python3
"""ABUTRON APEX SMC/ICT deterministic, non-executing shadow confirmer.

Security contract: consumes only completed OHLC broker bars and a previously
produced APEX research scanner document. Cannot produce order requests, modify
accounts or authorize trading. No outbound I/O. No executable integration hooks.
"""
from __future__ import annotations
import argparse
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path

SYMBOLS = (
    "Volatility 10 Index.0", "Volatility 25 Index.0", "Volatility 50 Index.0",
    "Volatility 75 Index.0", "Volatility 100 Index.0",
    "Crash 150 Index.0", "Crash 300 Index.0", "Crash 600 Index.0", "Crash 1000 Index.0",
    "Boom 150 Index.0", "Boom 300 Index.0", "Boom 600 Index.0", "Boom 1000 Index.0",
)
FRAMES = ("M1", "M5", "M15", "H1", "H4", "D1")
SECONDS = dict(zip(FRAMES, (60, 300, 900, 3600, 14400, 86400)))
SCHEMA = "abutron.apex.smc_ict.confirmation_shadow.v1"
WEIGHTS = dict(structure=25, liquidity=25, zone=20, higher_timeframe=20, displacement=10)
THRESHOLD = 65  # Hypothesis only; not optimized or production-approved.


def family(symbol):
    return "Crash" if symbol.startswith("Crash ") else "Boom" if symbol.startswith("Boom ") else "Volatility"


def finite(v):
    return type(v) in (int, float) and math.isfinite(float(v))


def validate_bars(rows, tf, now=None, enforce_freshness=False):
    if not isinstance(rows, list) or len(rows) < 60:
        raise ValueError(f"INSUFFICIENT_{tf}_HISTORY")
    previous = -1
    for bar in rows:
        if not isinstance(bar, dict) or type(bar.get("time")) is not int or bar["time"] <= previous:
            raise ValueError(f"UNSORTED_OR_INVALID_{tf}_TIMESTAMPS")
        previous = bar["time"]
        vals = [bar.get(k) for k in ("open", "high", "low", "close")]
        if any(not finite(v) or v <= 0 for v in vals):
            raise ValueError(f"INVALID_{tf}_OHLC")
        o, h, l, c = vals
        if h < max(o, c) or l > min(o, c) or h < l:
            raise ValueError(f"INCONSISTENT_{tf}_OHLC")
        if now is not None and bar["time"] + SECONDS[tf] > now + 1:
            raise ValueError(f"INCOMPLETE_{tf}_CANDLE")
    if enforce_freshness and tf in ("M1", "M5") and now - rows[-1]["time"] > 900:
        raise ValueError(f"STALE_{tf}_CANDLE")


def validate_market(market, *, now=None, enforce_freshness=False):
    if not isinstance(market, dict) or market.get("schema") != "apex.mt5.market.v1" or market.get("source") != "Deriv DEMO MT5" or market.get("execution_enabled") is not False:
        raise ValueError("UNTRUSTED_MARKET_SOURCE")
    data = market.get("data")
    if not isinstance(data, dict) or set(data) != set(SYMBOLS):
        raise ValueError("INCORRECT_SYMBOL_UNIVERSE")
    for symbol, frames in data.items():
        if not isinstance(frames, dict) or set(frames) != set(FRAMES):
            raise ValueError(f"INCOMPLETE_TIMEFRAMES_{symbol}")
        for tf in FRAMES:
            validate_bars(frames[tf], tf, now=now, enforce_freshness=enforce_freshness)
    return data


def pivots(rows, left=3, right=3):
    """Only confirmed pivots: the required right candles MUST already be closed."""
    high, low = [], []
    for i in range(left, len(rows) - right):
        h = rows[i]["high"]
        l = rows[i]["low"]
        if all(h > rows[k]["high"] for k in range(i-left, i+right+1) if k != i):
            high.append((i, h))
        if all(l < rows[k]["low"] for k in range(i-left, i+right+1) if k != i):
            low.append((i, l))
    return high, low


def structure(rows):
    highs, lows = pivots(rows)
    bias = "MIXED"
    if len(highs) >= 2 and len(lows) >= 2:
        if highs[-1][1] > highs[-2][1] and lows[-1][1] > lows[-2][1]:
            bias = "UP"
        elif highs[-1][1] < highs[-2][1] and lows[-1][1] < lows[-2][1]:
            bias = "DOWN"
    prior, last = rows[-2], rows[-1]
    # The most recent confirmed pivot is defined without using a future candle.
    up = bool(highs and prior["close"] <= highs[-1][1] and last["close"] > highs[-1][1])
    down = bool(lows and prior["close"] >= lows[-1][1] and last["close"] < lows[-1][1])
    if up and not down:
        return {"direction":"BUY", "event":"CHoCH" if bias == "DOWN" else "BOS", "prior_bias":bias, "level":highs[-1][1]}
    if down and not up:
        return {"direction":"SELL", "event":"CHoCH" if bias == "UP" else "BOS", "prior_bias":bias, "level":lows[-1][1]}
    return {"direction":None, "event":None, "prior_bias":bias, "level":None}



def recent_structure(rows, *, lookback=6):
    """Keep a real closed-bar BOS/CHoCH actionable for later ICT retests.

    Search only completed prefixes; never use future candles to infer a pivot.
    Keep at most six M5 decision bars (30 minutes) and invalidate an event if a
    subsequent candle closes decisively through its broken pivot. A remembered
    event is structural EVIDENCE, not an entry or permission to submit orders.
    The existing SMC score, ICT timing, AI agreement and risk gates still apply.
    """
    if type(lookback) is not int or not 1 <= lookback <= 6:
        raise ValueError("INVALID_STRUCTURE_RETENTION_WINDOW")
    for age in range(min(lookback, max(0, len(rows)-59))):
        prefix = rows if age == 0 else rows[:-age]
        event = structure(prefix)
        if event.get("event") not in ("BOS", "CHoCH"):
            continue
        level = event["level"]
        direction = event["direction"]
        if direction not in ("BUY", "SELL") or not finite(level):
            continue
        trailing = rows[len(prefix):]
        atr = average_true_range(prefix)
        tolerance = max(.5*atr, 1e-8)
        invalidated = any(
            (direction == "BUY" and b["close"] < level-tolerance) or
            (direction == "SELL" and b["close"] > level+tolerance)
            for b in trailing
        )
        if invalidated:
            return {"direction":None, "event":None, "prior_bias":event["prior_bias"],
                    "level":level, "event_bar_time":prefix[-1]["time"],
                    "age_bars":age, "invalidated":True}
        return {**event, "event_bar_time":prefix[-1]["time"],
                "age_bars":age, "invalidated":False}
    return {"direction":None, "event":None, "prior_bias":"MIXED",
            "level":None, "event_bar_time":None,
            "age_bars":None, "invalidated":False}


def liquidity_sweep(rows, lookback=16, recent=3):
    """Sweep means wick-through and close-back-inside previous completed range."""
    found = None
    for i in range(max(lookback, len(rows)-recent), len(rows)):
        prior = rows[i-lookback:i]
        if len(prior) < lookback:
            continue
        high, low = max(x["high"] for x in prior), min(x["low"] for x in prior)
        bar = rows[i]
        if bar["high"] > high and bar["close"] < high and bar["close"] < bar["open"]:
            found = {"direction":"SELL", "level":high, "bar_time":bar["time"]}
        if bar["low"] < low and bar["close"] > low and bar["close"] > bar["open"]:
            found = {"direction":"BUY", "level":low, "bar_time":bar["time"]}
    return found


def average_true_range(rows, lookback=14):
    window = rows[-(lookback + 1):]
    if len(window) < lookback+1:
        return 0.0
    trs = []
    for i in range(1, len(window)):
        x, prev = window[i], window[i-1]["close"]
        trs.append(max(x["high"]-x["low"], abs(x["high"]-prev), abs(x["low"]-prev)))
    return sum(trs)/len(trs)


def displacement(rows, recent=3):
    found = None
    for i in range(max(21, len(rows)-recent), len(rows)):
        x = rows[i]
        hist = [abs(z["close"]-z["open"]) for z in rows[i-20:i]]
        median_body = statistics.median(hist)
        body = abs(x["close"]-x["open"])
        span = x["high"] - x["low"]
        if median_body <= 0 or span <= 0 or body < 1.5*median_body or body/span < .65:
            continue
        direction = "BUY" if x["close"] > x["open"] else "SELL"
        if direction == "BUY" and x["close"] <= rows[i-1]["high"]:
            continue
        if direction == "SELL" and x["close"] >= rows[i-1]["low"]:
            continue
        found = {"direction":direction, "bar_time":x["time"], "body_multiple":round(body/median_body,3)}
    return found


def fvg_retests(rows, min_gap_atr=.10, last_n=48):
    """Causal three-bar gap; require later overlap, not the formation candle."""
    atr = average_true_range(rows)
    if atr <= 0:
        return []
    items = []
    start = max(2, len(rows)-last_n)
    for i in range(start, len(rows)-1):
        a, c = rows[i-2], rows[i]
        if c["low"] > a["high"] and c["low"] - a["high"] >= min_gap_atr*atr:
            zone, direction = (a["high"], c["low"]), "BUY"
        elif a["low"] > c["high"] and a["low"] - c["high"] >= min_gap_atr*atr:
            zone, direction = (c["high"], a["low"]), "SELL"
        else:
            continue
        later = rows[i+1:]
        hits = [j for j,b in enumerate(later) if b["low"] <= zone[1] and b["high"] >= zone[0]]
        if hits and later[hits[-1]]["time"] >= rows[-3]["time"]:
            # Old retests do not confirm today's entry; only fresh confirmations count.
            items.append({"direction":direction, "created_bar":c["time"], "retested_bar":later[hits[-1]]["time"], "zone":zone})
    return items


def order_block_retests(rows, recent=48):
    """Rule-based proxy, NOT a claim of institutional order-flow visibility."""
    blocks = []
    for i in range(max(21,len(rows)-recent), len(rows)-2):
        x, y = rows[i], rows[i+1]
        typical = statistics.median(abs(z["close"]-z["open"]) for z in rows[i-20:i])
        if typical <= 0:
            continue
        bull = x["close"] < x["open"] and y["close"] > x["high"] and y["close"] > y["open"] and y["close"]-y["open"] > 1.5*typical
        bear = x["close"] > x["open"] and y["close"] < x["low"] and y["close"] < y["open"] and y["open"]-y["close"] > 1.5*typical
        if not bull and not bear:
            continue
        future = rows[i+2:]
        if any(z["low"] <= x["high"] and z["high"] >= x["low"] and z["time"] >= rows[-3]["time"] for z in future):
            blocks.append({"direction":"BUY" if bull else "SELL", "created_bar":x["time"], "zone":(x["low"],x["high"])})
    return blocks


def spike_diagnostics(rows, spike_direction):
    """Descriptive spike frequency only; no orders and no inferred institution."""
    recent = rows[-60:]
    sizes = [x["high"]-x["low"] for x in recent]
    median = statistics.median(sizes)
    hits = []
    if median > 0:
        for i,x in enumerate(recent):
            tail = (x["high"]-max(x["open"],x["close"])) if spike_direction=="UP" else (min(x["open"],x["close"])-x["low"])
            if sizes[i]>=2.5*median and tail>=.5*sizes[i]:hits.append(x["time"])
    return {"expected_wick":"UP" if spike_direction=="UP" else "DOWN","last_60_spike_count":len(hits),
            "last_observed_spike_time":hits[-1] if hits else None,
            "median_range":round(median,6)}


def premium_discount(rows, direction, lookback=60):
    bars = rows[-lookback:]
    high, low = max(x["high"] for x in bars), min(x["low"] for x in bars)
    if high <= low:
        return "UNDEFINED"
    mid = low+(high-low)/2
    return "FAVORABLE" if (rows[-1]["close"] <= mid if direction == "BUY" else rows[-1]["close"] >= mid) else "UNFAVORABLE"


def evaluate(rows, signal, higher_tf_signal, *, threshold=THRESHOLD):
    if signal not in ("BUY", "SELL"):
        return {"status":"NO_BASE_SIGNAL", "score":0, "features":{}, "reasons":["APEX_NO_QUALIFIED_BASE_SIGNAL"]}
    structure_event=recent_structure(rows)
    sweep=liquidity_sweep(rows)
    displace=displacement(rows)
    fvg=fvg_retests(rows)
    ob=order_block_retests(rows)
    matched_zone=next((f for f in reversed(fvg) if f["direction"]==signal),None)
    matched_ob=next((b for b in reversed(ob) if b["direction"]==signal),None)
    has_structure=structure_event["direction"]==signal
    has_sweep=bool(sweep and sweep["direction"]==signal)
    has_zone=bool(matched_zone or matched_ob)
    has_htf=higher_tf_signal==signal
    has_displacement=bool(displace and displace["direction"]==signal)
    flags={"structure":has_structure,"liquidity":has_sweep,"zone":has_zone,"higher_timeframe":has_htf,"displacement":has_displacement}
    score=sum(WEIGHTS[k] for k,v in flags.items() if v)
    evidence=sum((has_structure,has_sweep,has_zone,has_displacement))
    passed=score>=threshold and has_htf and evidence>=2 and (has_structure or has_sweep)
    reasons=[]
    if not has_htf:reasons.append("HIGHER_TIMEFRAME_CONFLICT")
    if not (has_structure or has_sweep):reasons.append("NO_STRUCTURE_OR_SWEEP_CONFIRMATION")
    if evidence<2:reasons.append("INSUFFICIENT_INDEPENDENT_EVIDENCE")
    if score<threshold:reasons.append("BELOW_RESEARCH_THRESHOLD")
    return {"status":"RESEARCH_CONFIRMED" if passed else "RESEARCH_REJECTED",
            "score":score,"flags":flags,"evidence_groups":evidence,"reasons":reasons,
            "features":{"structure":structure_event,"liquidity_sweep":sweep,"displacement":displace,
                        "fvg_retest":matched_zone,"order_block_proxy_retest":matched_ob,
                        "premium_discount":premium_discount(rows,signal),"atr14":average_true_range(rows)}}


def assess(market, scanner, *, now=None, enforce_freshness=True):
    now=time_now() if now is None else now
    data=validate_market(market,now=now,enforce_freshness=enforce_freshness)
    if (not isinstance(scanner,dict) or scanner.get("schema")!="apex.scanner.shadow.v1"
        or scanner.get("orders_enabled") is not False or scanner.get("live_enabled") is not False
        or scanner.get("source")!="Deriv DEMO MT5" or scanner.get("symbol_count")!=13):
        raise ValueError("UNTRUSTED_APEX_RESEARCH_SCANNER")
    instruments=scanner.get("instruments")
    if not isinstance(instruments,list) or len(instruments)!=13:
        raise ValueError("INVALID_APEX_INSTRUMENTS")
    lookup={r.get("symbol"):r for r in instruments if isinstance(r,dict)}
    if set(lookup)!=set(SYMBOLS):raise ValueError("APEX_SYMBOL_MISMATCH")
    output=[]
    for symbol in SYMBOLS:
        row=lookup[symbol]; bars=data[symbol]["M5"]
        # Fail closed: cannot confirm a different or stale candle than APEX.
        if row.get("last_closed_m5") != bars[-1]["time"] or row.get("strategy") != "apex_ema_rsi_mtf_research_v1":
            result={"status":"INVALID_BASELINE_BAR_OR_STRATEGY","score":0,"reasons":["BASELINE_MISMATCH"],"features":{}}
        else:
            result=evaluate(bars,row.get("proposal"),row.get("higher_tf_signal"))
        if family(symbol)!="Volatility":
            result["research_observations"]={
                "BUY":evaluate(bars,"BUY",row.get("higher_tf_signal")),
                "SELL":evaluate(bars,"SELL",row.get("higher_tf_signal")),
                "spike_diagnostics":spike_diagnostics(bars,"UP" if family(symbol)=="Boom" else "DOWN")}
            result["status"]="SPIKE_FAMILY_RESEARCH_ONLY"
            result.setdefault("reasons",[]).append("NO_SPIKE_FAMILY_EXECUTION_AUTHORIZATION")
        output.append({"symbol":symbol,"family":family(symbol),"apex_proposal":row.get("proposal"),
                       "baseline_m5_time":row.get("last_closed_m5"),**result,
                       "execution_authorized":False,"trade_ready":False,"orders_enabled":False})
    return {"schema":SCHEMA,"generated_at_utc":datetime.fromtimestamp(now,timezone.utc).isoformat(),
            "source":"Deriv DEMO MT5 completed candles","base_strategy":"apex_ema_rsi_mtf_research_v1",
            "policy":"SHADOW_ONLY_NO_ORDER_AUTHORITY","orders_enabled":False,"execution_authorized":False,
            "weights":WEIGHTS,"research_threshold":THRESHOLD,"instruments":output}


def time_now():
    return datetime.now(timezone.utc).timestamp()


def main():
    p=argparse.ArgumentParser(description="Non-executing APEX SMC/ICT research confirmation")
    p.add_argument("--market",type=Path,required=True)
    p.add_argument("--scanner",type=Path,required=True)
    p.add_argument("--allow-historical",action="store_true",help="Disable freshness only for offline replay, never execution")
    args=p.parse_args()
    # Read-only operation. JSON output to stdout; no file, order, account, or DB writes.
    result=assess(json.loads(args.market.read_text()),json.loads(args.scanner.read_text()),
                  enforce_freshness=not args.allow_historical)
    print(json.dumps(result,separators=(',',':'),allow_nan=False))


if __name__=="__main__":main()
