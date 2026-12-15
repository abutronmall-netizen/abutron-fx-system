"""Eddi 5 % auto-lot sizing (David 11 Dec 2026 05:21 SAST, pt627u "Yes but @ 5% auto-lot size per account equity for eddi too").
Mirrors Research OS (ros_live_runner): risk budget = 5 % of account equity in USD (USC/100, EUR x live IC EURUSD mid, stale/missing -> 1.0 so the lot can only get smaller),
lot per TP leg = floor_to_step(budget / (legs x USD risk per 1.00 lot at the stop)). If that is below the broker minimum: keep the minimum lot on as many legs as the budget
allows (first TPs, same SL); if not even ONE minimum-lot leg fits the budget -> floor trade: 1 leg of the minimum lot, allowed only when margin <= 50 % of free margin and the
stop risk <= 100 % of equity. Open-risk: account cap 15 % (a FIRST floor trade - nothing open - may bypass it); any open copier ticket with stop risk > 20 % of equity blocks new eddi entries.
Pure functions (no I/O except fx_usd_per_eur); the copier adapter feeds them."""
import math, os, time

def floor_step(x, step):
    return math.floor(x / step + 1e-9) * step

def fx_usd_per_eur(path, max_age_s=600, now=None):
    """USD per 1 EUR from the IC quotes export (tab rows: EURUSD<TAB>EURUSD<TAB>time<TAB>bid<TAB>ask). Stale / missing -> (1.0, reason). Same rule as ros_live_runner.usd_per_ccy."""
    now = time.time() if now is None else now
    try:
        if now - os.stat(path).st_mtime > max_age_s: return 1.0, "EURUSD_STALE_FALLBACK_1.0"
        for ln in open(path, errors="replace").read().splitlines():
            r = ln.split("\t")
            if len(r) >= 5 and r[0] == "EURUSD":
                bid, ask = float(r[3]), float(r[4])
                if 0.5 < bid <= ask < 2.5: return round((bid + ask) / 2.0, 5), "IC_EURUSD_MID"
    except (OSError, ValueError): pass
    return 1.0, "EURUSD_MISSING_FALLBACK_1.0"

def size_eddi(eq, fx, plr_usd, nlegs, vmin, vstep, hard_max, free_margin, mpl, open_risks_usd, risk_pct=0.05, cap_pct=0.15, block_pct=0.20,
              floor_margin_frac=0.50, floor_max_pct=1.00, margin_use=0.80):
    """eq = equity in ACCOUNT currency, fx = USD per 1 account-currency unit, plr_usd = USD loss per 1.00 lot at this stop (all legs same SL), nlegs = TP legs wanted,
    free_margin / mpl in account currency (None = unknown), open_risks_usd = stop risk in USD of each open copier ticket (float('inf') = no SL).
    -> (lot, legs, info). lot None = skip (info['skip_reason'])."""
    info = dict(sizer="EDDI_5PCT", risk_pct=risk_pct, fx_usd_per_ccy=fx, vmin=vmin, vstep=vstep, legs_wanted=nlegs)
    def skip(why, **kw): info.update(decision="SIZER_SKIP", skip_reason=why, **kw); return None, 0, info
    eq_usd = eq * fx
    info.update(equity=round(eq, 2), equity_usd=round(eq_usd, 4), plr_usd=round(plr_usd, 4))
    if not (eq_usd > 0): return skip("NO_LIVE_EQUITY")
    if not (plr_usd > 0) or nlegs < 1 or not (vstep > 0) or not (vmin > 0): return skip("BAD_SIZING_INPUT")
    budget = risk_pct * eq_usd; info["budget_usd"] = round(budget, 4)
    big = [r for r in open_risks_usd if r > block_pct * eq_usd + 1e-9]
    if big: return skip("OPEN_TRADE_STOP_RISK_OVER_%gPCT" % (block_pct * 100), open_trades_over=len(big), max_open_trade_risk_usd=(None if max(big) == float("inf") else round(max(big), 2)))
    cur = sum(open_risks_usd); n_open = len(open_risks_usd); allow = cap_pct * eq_usd - cur
    info.update(open_risk_usd=round(cur, 4), open_tickets=n_open, open_cap_usd=round(cap_pct * eq_usd, 4))
    lot = min(floor_step(budget / (nlegs * plr_usd), vstep), hard_max); legs = nlegs; floor = False
    if lot < vmin - 1e-9:
        n = int((budget + 1e-9) // (vmin * plr_usd)); lot = vmin
        if n >= 1: legs = min(nlegs, n); info["legs_dropped_to_fit_budget"] = nlegs - legs
        else:
            floor = True; legs = 1
            fr = vmin * plr_usd; info.update(floor=True, floor_why="5PCT_BELOW_MIN_LOT", floor_risk_usd=round(fr, 4), floor_risk_pct=round(100 * fr / eq_usd, 2))
            if fr > floor_max_pct * eq_usd + 1e-9: return skip("FLOOR_RISK_%.0fPCT_ABOVE_%gPCT_OF_EQUITY" % (100 * fr / eq_usd, floor_max_pct * 100))
    elif lot < vmin: lot = vmin
    if free_margin is not None and mpl:
        need = legs * lot * mpl; info.update(margin_per_lot=mpl, free_margin=round(free_margin, 2), margin_need=round(need, 2))
        if floor:
            if need > floor_margin_frac * free_margin + 1e-9: return skip("FLOOR_MARGIN_%.0fPCT_OF_FREE_ABOVE_%.0fPCT" % (100 * need / max(free_margin, 1e-9), 100 * floor_margin_frac))
        elif need > margin_use * free_margin + 1e-9:
            l2 = floor_step(margin_use * free_margin / (legs * mpl), vstep)
            if l2 >= vmin - 1e-9: lot = round(l2, 2); info["margin_scaled_lot"] = lot
            else:
                n2 = int((margin_use * free_margin + 1e-9) // (mpl * vmin))
                if n2 < 1: return skip("NO_MARGIN")
                lot = vmin; legs = min(legs, n2); info["margin_scaled_legs"] = legs
    elif floor: return skip("FLOOR_MARGIN_UNKNOWN")
    risk = legs * lot * plr_usd
    if risk > allow + 1e-9:
        if floor and n_open == 0: info["floor_bypassed_open_risk_cap"] = True
        elif floor: return skip("FLOOR_OPEN_RISK_%.1f_PLUS_%.2f_EXCEEDS_CAP_%.0fPCT" % (cur, risk, cap_pct * 100))
        else:
            l2 = floor_step(max(allow, 0) / (legs * plr_usd), vstep)
            if l2 >= vmin - 1e-9: lot = round(min(lot, l2), 2); info["open_cap_scaled_lot"] = lot
            else:
                n2 = int((max(allow, 0) + 1e-9) // (vmin * plr_usd))
                if n2 < 1: return skip("OPEN_RISK_%.1f_PLUS_MIN_%.2f_EXCEEDS_CAP_%.0fPCT" % (cur, vmin * plr_usd, cap_pct * 100))
                lot = vmin; legs = min(legs, n2); info["open_cap_scaled_legs"] = legs
            risk = legs * lot * plr_usd
    lot = round(lot, 2); risk = legs * lot * plr_usd
    info.update(decision="EDDI_5PCT_OK", lot=lot, legs=legs, risk_usd=round(risk, 4), risk_pct_real=round(100 * risk / eq_usd, 2), risk_ccy=round(risk / fx, 4) if fx > 0 else None)
    return lot, legs, info


def size_eddi_ladder(eq, fx, plr_usd, nlegs, vmin, vstep, hard_max, free_margin, mpl, open_risks_usd, open_cap_pct=1.00, margin_frac=0.50, ceiling_pct=1.00):
    """David 11 Dec 2026 (pt629u, final 05:39 SAST "No split"): EQUITY STEP LADDER. The band lot (lot_ladder.py: <200 0.01x1, 200-999 0.02x2, 1000-4999 0.03x2, 5000-9999 0.05x3, >=10000 0.10x4)
    is PER LEG; TP1..TPN each get it in full, a signal with fewer TPs uses only those. Guards are measured on the TOTAL across legs: stop risk <= 100 % of equity, margin <= 50 % of free
    margin, total open stop risk (open tickets + this signal) <= 100 % of equity (an open ticket without SL blocks). If a guard fails, legs are dropped from the last TP backwards
    (a leg is never shrunk below the band lot); if even one leg fails -> skip. Same return shape as size_eddi (+ info['leg_lots'])."""
    info = dict(sizer="EDDI_LADDER", fx_usd_per_ccy=fx, vmin=vmin, vstep=vstep, legs_wanted=nlegs)
    def skip(why, **kw): info.update(decision="SIZER_SKIP", skip_reason=why, **kw); return None, 0, info
    try:
        import sys as _s
        if "/opt/abutron-lot-ladder" not in _s.path: _s.path.insert(0, "/opt/abutron-lot-ladder")
        import lot_ladder as LL
    except ImportError: return skip("LADDER_MODULE_UNAVAILABLE")
    eq_usd = eq * fx
    info.update(equity=round(eq, 2), equity_usd=round(eq_usd, 4), plr_usd=round(plr_usd, 4))
    if not (eq_usd > 0): return skip("NO_LIVE_EQUITY")
    if not (plr_usd > 0) or nlegs < 1 or not (vstep > 0) or not (vmin > 0): return skip("BAD_SIZING_INPUT")
    lot_full = LL.ladder_lot(eq_usd, vmin, vstep, 1e9); lot = LL.ladder_lot(eq_usd, vmin, vstep, hard_max)
    n0 = LL.ladder_legs(eq_usd, nlegs)
    cur = sum(open_risks_usd)
    info.update(band_lot=lot, band_lot_unclamped=lot_full, clamped_to_max=(lot < lot_full - 1e-9), band_legs=LL.band(eq_usd)[1], open_tickets=len(open_risks_usd),
                open_risk_usd=(None if cur == float("inf") else round(cur, 4)), open_cap_usd=round(open_cap_pct * eq_usd, 4))
    if cur == float("inf"): return skip("LADDER_OPEN_TICKET_WITHOUT_SL")
    last_why = None
    for n in range(n0, 0, -1):
        total_lot = round(lot * n, 2); risk = total_lot * plr_usd
        if risk > ceiling_pct * eq_usd + 1e-9: last_why = "LADDER_STOP_RISK_%.0fPCT_ABOVE_%.0fPCT_OF_EQUITY" % (100 * risk / eq_usd, ceiling_pct * 100); continue
        if free_margin is None or not mpl: last_why = "LADDER_MARGIN_UNKNOWN"; continue
        need = total_lot * mpl
        if need > margin_frac * free_margin + 1e-9: last_why = "LADDER_MARGIN_%.0fPCT_OF_FREE_ABOVE_%.0fPCT" % (100 * need / max(free_margin, 1e-9), margin_frac * 100); continue
        if cur + risk > open_cap_pct * eq_usd + 1e-9: last_why = "LADDER_OPEN_RISK_%.0fPCT_PLUS_%.0fPCT_ABOVE_%.0fPCT" % (100 * cur / eq_usd, 100 * risk / eq_usd, open_cap_pct * 100); continue
        info.update(decision="EDDI_LADDER_OK", lot=lot, ladder=True, leg_lots=[lot] * n, legs=n, legs_dropped=nlegs - n, total_lot=total_lot, margin_per_lot=mpl, free_margin=round(free_margin, 2),
                    margin_need=round(need, 2), risk_usd=round(risk, 4), risk_pct_real=round(100 * risk / eq_usd, 2), risk_ccy=round(risk / fx, 4) if fx > 0 else None)
        return lot, n, info
    return skip(last_why or "LADDER_NO_LEGS", legs_tried=n0)
