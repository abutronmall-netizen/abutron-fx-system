import sys,re
f='/opt/abutron-ros-live/ros_live_runner.py'
s=open(f).read()
def sub(old,new,c=1):
    global s
    n=s.count(old)
    if n!=c: sys.exit("MISMATCH %d (want %d): %s"%(n,c,old[:110]))
    s=s.replace(old,new)
sub('minlot_cap=5.0, label="JM_LIVE_3304", copier_magic=731304, usd_per_ccy=0.01)','minlot_cap=5.0, label="JM_LIVE_3304", copier_magic=731304, usd_per_ccy=0.01, btc=True)')
sub('minlot_cap=5.0, label="UM_LIVE_9516", copier_magic=0, usd_per_ccy=None)','minlot_cap=5.0, label="UM_LIVE_9516", copier_magic=0, usd_per_ccy=None, btc=False)')
sub('RUNNER_SYM = "XAUUSD.r"   # ic_demo_runner / research plan name\n','''RUNNER_SYM = "XAUUSD.r"   # ic_demo_runner / research plan name
# AF-jm-btc (David 12 Dec 2026 01:24 SAST approved BTC on JM live 3304): BTCUSD through the same ABXROS channel. JM only (profile btc=True);
# the EA resolves the terminal's BTC symbol (e.g. BTCUSD.c) and publishes SPEC/TICK/MPL BTCUSD + BTC_SYMBOL in ABXROS_STATE_V1.txt.
# Ultima (btc=False) is unchanged. Sizing, 85% confidence floor, ladder/risk caps and MAX_OPEN apply exactly as for gold.
BTC = "BTCUSD"
RSYM = {"XAUUSD.r": SYM, "BTCUSD": BTC}   # Research OS runner symbol -> EA canonical symbol
''')
sub('def read_ros_channel(magic):','''def read_btc(fx):
    """BTCUSD spec from the EA's ABXROS state rows. Returns (dict(spec, mpl, terminal_symbol) | None, why)."""
    if not P.get("btc"):
        return None, "BTC_OFF_FOR_" + ACCT
    st, why = _rows("ABXROS_STATE_V1.txt", "ABXROS_STATE_V1")
    if st is None:
        return None, "ROS_STATE_" + why
    gmt, off, rows = st
    spec = next((r for r in rows if r[0] == "SPEC" and len(r) == 13 and r[1] == BTC), None)
    tick = next((r for r in rows if r[0] == "TICK" and len(r) >= 5 and r[1] == BTC), None)
    if not spec or not tick:
        return None, "EA_NO_BTC_SPEC"
    try:
        s = dict(symbol=BTC, digits=int(spec[2]), bid=float(spec[3]), ask=float(spec[4]), contract_size=float(spec[5]),
                 stops_level=int(spec[6]), freeze_level=int(spec[7]), volume_min=float(spec[8]), volume_step=float(spec[9]),
                 volume_max=float(spec[10]), filling=int(spec[11]), point=float(spec[12]), tick_size=float(tick[2]),
                 tick_value_loss=float(tick[3]) * fx, tick_value_profit=float(tick[3]) * fx, tick_time_server=gmt + off, trade_mode=4,
                 tick_value_source="EA_TICK_x_%g_USD_PER_%s" % (fx, P["currency"]))
    except ValueError:
        return None, "EA_BTC_SPEC_UNPARSEABLE"
    if not (s["bid"] > 0 and s["ask"] >= s["bid"] and s["tick_size"] > 0 and s["tick_value_loss"] > 0 and s["volume_min"] > 0):
        return None, "EA_BTC_SPEC_INVALID"
    mplv = next((float(r[2]) for r in rows if r[0] == "MPL" and len(r) == 3 and r[1] == BTC), None)
    tsym = next((r[1] for r in rows if len(r) == 2 and r[0] == "BTC_SYMBOL"), None)
    return dict(spec=s, mpl=mplv, terminal_symbol=tsym), ""


def read_ros_channel(magic):''')
# open_risk per position spec
sub('''def open_risk(positions, spec, rs_open, rs_max):
    tot = 0.0
    for p in positions:
        if not p["sl"] > 0:
            return None
        tot += abs(p["price"] - p["sl"]) / spec["tick_size"] * spec["tick_value_loss"] * p["volume"]''','''def open_risk(positions, specs, rs_open, rs_max):
    tot = 0.0
    for p in positions:
        spec = specs.get(p["sym"])
        if not p["sl"] > 0 or spec is None:
            return None
        tot += abs(p["price"] - p["sl"]) / spec["tick_size"] * spec["tick_value_loss"] * p["volume"]''')
# send_request
sub('def send_request(login, server, cand, vol, otype, price, magic):','def send_request(login, server, cand, vol, otype, price, magic, sym=SYM, digits=2):')
sub('''"OPEN", SYM, cand["direction"], otype, "%.2f" % vol,
                        "%.2f" % price, "%.2f" % cand["stop_loss"], "%.2f" % cand["take_profit"], "0",''','''"OPEN", sym, cand["direction"], otype, "%.2f" % vol,
                        "%.*f" % (digits, price), "%.*f" % (digits, cand["stop_loss"]), "%.*f" % (digits, cand["take_profit"]), "0",''')
# run_pass: specs
sub('''    own = list(ros_pos or [])
    acct = {"specs": {SYM: a["spec"]}, "offset": a["offset"], "magic": magic, "positions": list(a["copier_positions"]) + own,
            "equity": a["equity_usd"]}
    cands, info = R.ros_candidates(acct, {}, {SYM})''','''    own = list(ros_pos or [])
    btc, btc_why = read_btc(a["fx"])
    specs = {SYM: a["spec"]}
    mpls = {SYM: a["mpl"]}
    if btc:
        specs[BTC] = btc["spec"]
        mpls[BTC] = btc["mpl"]
    st["btc"] = {"enabled_for_account": bool(P.get("btc")), "spec_published": bool(btc), "why": btc_why or "OK",
                 "terminal_symbol": (btc or {}).get("terminal_symbol")}
    acct = {"specs": dict(specs), "offset": a["offset"], "magic": magic, "positions": list(a["copier_positions"]) + own,
            "equity": a["equity_usd"]}
    cands, info = R.ros_candidates(acct, {}, set(specs))''')
sub('''        rec = dict(candidate_id=cand["candidate_id"], symbol=SYM, side=cand["direction"], price=cand["price"],''','''        canon = RSYM.get(cand["symbol"], SYM)
        spec, mplv = specs[canon], mpls.get(canon)
        rec = dict(candidate_id=cand["candidate_id"], symbol=canon, side=cand["direction"], price=cand["price"],''')
sub('''        vol, sz = (ladder_size(eu, cand["price"], cand["stop_loss"], a["spec"], max_lot) if ladder else size(eu, cand["price"], cand["stop_loss"], a["spec"], risk_pct, minlot_max, max_lot, floor=floor))''','''        vol, sz = (ladder_size(eu, cand["price"], cand["stop_loss"], spec, max_lot) if ladder else size(eu, cand["price"], cand["stop_loss"], spec, risk_pct, minlot_max, max_lot, floor=floor))''')
sub('''orisk = open_risk(a["copier_positions"] + own, a["spec"], rs_open,''','''orisk = open_risk(a["copier_positions"] + own, specs, rs_open,''')
sub('''            need = (a["mpl"] or 0) * vol
            if not a["mpl"] or a["free_margin"] is None''','''            need = (mplv or 0) * vol
            if not mplv or a["free_margin"] is None''')
sub('''"margin": {"needed": round(need, 2), "free": a["free_margin"], "mpl": a["mpl"]}''','''"margin": {"needed": round(need, 2), "free": a["free_margin"], "mpl": mplv}''') if False else None
sub('''margin={"needed": round(need, 2), "free": a["free_margin"], "mpl": a["mpl"]}''','''margin={"needed": round(need, 2), "free": a["free_margin"], "mpl": mplv}''')
sub('''            big = [p for p in own if p["sl"] > 0 and abs(p["price"] - p["sl"]) / a["spec"]["tick_size"] * a["spec"]["tick_value_loss"]
                   * p["volume"] > eu * 0.20]''','''            big = [p for p in own if p["sl"] > 0 and p["sym"] in specs and abs(p["price"] - p["sl"]) / specs[p["sym"]]["tick_size"] * specs[p["sym"]]["tick_value_loss"]
                   * p["volume"] > eu * 0.20]''')
sub('batch.append({"sym": RUNNER_SYM, "side": cand["direction"], "risk": sz["risk"]})','batch.append({"sym": cand["symbol"], "side": cand["direction"], "risk": sz["risk"]})',2)
sub('rid, ack = send_request(login, server, cand, vol, otype, px, magic)','rid, ack = send_request(login, server, cand, vol, otype, px, magic, canon, int(spec["digits"]))')
open(f,'w').write(s)
print("runner patched")

