#!/usr/bin/env python3
"""ABUTRON SMC method bot (David Walker 8 Dec 2026: "put his SMC method live as a bot on the DEMO accounts").
Exact rules of the backtest in /workspace/telegram/smc_method/REPORT.md section 7 (agent box; method3.py):
  trigger = FXTV/PAT XAUUSD signal (direction + time only; channel entry/SL/TP ignored), watch window 4h (CHoCH up to 15 min before the post counts)
  M5 CHoCH in the signal direction -> its order block; price must depart >= max($1, OB height) and come back to the OB near edge -/+ $2 (limit)
  M15 k=3 dealing range: buys only below EQ, sells only above EQ; TP1 = EQ (half), TP2 = range end (half), break-even on TP2 leg after TP1 closes
  SL = swept swing extreme before the OB + $1 (fallback: impulse-leg extreme + $1); one trade per signal; identical setups across signals taken once.
Signals are read from the Telegram copier's signals.jsonl (this bot never touches Telegram). Bars: closed bars only from the IC terminal export
ABXIC_TRADE_BARS_V1 (server time -> UTC via the file's GMT offset). Orders go through the same VIP EA request channel as the copier
(IC EA v1.07 magic <num> / FP AbutronFPVipCopierV1 magic <num>, XAUUSD.r) with their own leg tags S (TP1) and T (TP2): broker comment VIPS<exp>/VIPT<exp>.
Sizing 1% equity per trade on the SL distance (both legs together), lot clamp [0.01, 1.00], shares the copier's 2% per-direction exposure cap
(the cap counts every VIP-magic ticket, copier and SMC), news filter from the copier's calendar, margin <= MARGIN_USE*free margin.
MIN_LOT_FLOOR=1: if risk sizing / exposure cap would skip, place ONE 0.01 leg (TP1 = EQ) if margin fits.
Flags: SMC_BOT=1 (else idle), SMC_LOG_ONLY=1 (decide + log, send nothing), kill file /etc/abutron/smc-bot.kill (no new orders, own pendings cancelled;
positions are never closed). Per-account copier kill files /etc/abutron/tg-copier-<acct>.kill are honoured too. DEMO only (CRM + EA guard checks).
Log: /var/lib/abutron-tg/smc.jsonl  state: smc_state.json  status: smc_status.json (merged into status.json by the copier)."""
import datetime as dt, json, math, os, sys, time, uuid
from pathlib import Path
import numpy as np
sys.path.insert(0, "/opt/abutron-tg"); sys.path.insert(0, "/opt/abutron-smc")
import copier as CP          # read-only helpers (CRM check, EA state readers, exposure, news); importing does not start the copier
import smc_core as SC

E_ = os.environ.get
SMC_BOT = E_("SMC_BOT", "0") == "1"; LOG_ONLY = E_("SMC_LOG_ONLY", "1") == "1"
ACCTS = [a.strip() for a in E_("SMC_ACCOUNTS", "").split(",") if a.strip() and a.strip() in CP.ACCOUNTS]
FEED = [a.strip() for a in E_("SMC_FEED_ACCOUNTS", "9839,9310").split(",") if a.strip() in CP.ACCOUNTS and CP.KIND.get(a.strip()) == "IC"]
RISK = float(E_("SMC_RISK_PCT", "0.01")); LMIN = float(E_("SMC_LOT_MIN", "0.01")); LMAX = float(E_("SMC_LOT_MAX", "1.00"))
W = int(E_("SMC_WINDOW_SEC", "14400")); PRE = int(E_("SMC_CHOCH_LOOKBACK_SEC", "900")); TOLR = float(E_("SMC_TOL", "2.0"))
BUF = float(E_("SMC_SL_BUF", "1.0")); SWEEP_LB = int(E_("SMC_SWEEP_LB", "50")); MIN_ROOM = float(E_("SMC_MIN_ROOM", "1.0"))
SOURCES = set(E_("SMC_SOURCES", "fxtv,pat").split(",")); TAG1 = E_("SMC_TAG_TP1", "S"); TAG2 = E_("SMC_TAG_TP2", "T")
FLOOR = E_("MIN_LOT_FLOOR", "0") == "1"; FLOOR_MAX = float(E_("FLOOR_MAX_RISK_PCT", "0.10")); MARGIN_USE = CP.MARGIN_USE; EXPO_PCT = CP.EXPO_CAP_PCT
KILL = Path("/etc/abutron/smc-bot.kill"); ROOT = CP.ROOT; CONTRACT = 100.0; LOOP = float(E_("SMC_LOOP_SEC", "5"))
STATE_P = ROOT / "smc_state.json"; SIG_P = ROOT / "signals.jsonl"
assert len(TAG1) == 1 and len(TAG2) == 1 and TAG1 not in "ABCDEFGHabcdefghij" and TAG2 not in "ABCDEFGHabcdefghij"

def now_iso(t=None): return dt.datetime.fromtimestamp(t if t else time.time(), dt.timezone.utc).isoformat(timespec="seconds")
def log(rec, name="smc.jsonl"):
    with open(ROOT / name, "a") as fh: fh.write(json.dumps(dict(rec, ts_utc=now_iso()), default=str) + "\n")
def load_state():
    try: return json.loads(STATE_P.read_text())
    except Exception: return dict(sigs={}, setups={}, sig_off=0, m1={}, m5={}, m15={})
def save_state():
    tmp = STATE_P.with_suffix(".tmp"); tmp.write_text(json.dumps(ST, default=str)); os.replace(tmp, STATE_P)
ST = load_state()

# ------------------------------------------------------------------ bars (closed only)
def read_bars(acct):
    p = CP.files(acct) / "ABXIC_TRADE_BARS_V1.txt"
    ln = p.read_text(errors="replace").replace("\r", "").split("\n")
    while ln and ln[-1] == "": ln.pop()
    if len(ln) < 6 or ln[0] != "ABXIC_TRADE_BARS_V1" or ln[1] != CP.CIDS[acct] or not ln[-1].startswith("END\t"): raise CP.Refuse("BARS_HEADER")
    if int(ln[-1].split("\t")[1]) != len(ln) - 5: raise CP.Refuse("BARS_COUNT")
    t_exp = int(ln[2]); off = int(ln[3])
    if not -5 <= time.time() - t_exp <= 180: raise CP.Refuse("BARS_STALE:%d" % (time.time() - t_exp))
    out = {"M1": {}, "M5": {}, "M15": {}}; SEC = {"M1": 60, "M5": 300, "M15": 900}
    for r in ln[4:-1]:
        x = r.split("\t")
        if len(x) < 8 or x[0] != "BAR" or x[1] != "XAUUSD" or x[2] not in out: continue
        tu = int(x[3]) - off
        if tu + SEC[x[2]] <= t_exp: out[x[2]][str(tu)] = [float(x[4]), float(x[5]), float(x[6]), float(x[7])]   # closed bars only (no repaint)
    return t_exp, out
def refresh_bars():
    err = None
    for acct in FEED:
        try:
            t_exp, out = read_bars(acct)
            for tf, d in out.items():
                st = ST.setdefault(tf.lower(), {}); st.update(d)
                keep = {"m1": 2 * 86400, "m5": 6 * 86400, "m15": 12 * 86400}[tf.lower()]
                for k in [k for k in st if int(k) < time.time() - keep]: del st[k]
            return acct, t_exp
        except Exception as ex: err = "%s:%s" % (acct, ex)
    raise CP.Refuse("NO_FEED " + str(err))
def arr(tf, upto, sec):
    d = ST[tf]; ks = sorted(int(k) for k in d if int(k) + sec <= upto)
    a = np.array([d[str(k)] for k in ks]) if ks else np.zeros((0, 4))
    return dict(t=np.array(ks, dtype=np.int64), o=a[:, 0] if len(ks) else a, h=a[:, 1] if len(ks) else a, l=a[:, 2] if len(ks) else a, c=a[:, 3] if len(ks) else a, sec=sec)

# ------------------------------------------------------------------ the method (decision part; pure given bars + time + live price)
def evaluate(sg, now, px, b5, b15, b1):
    """Advance one signal. Returns an action dict: WAIT / SKIP(reason) / PLACE(levels) / HOLD. sg is the per-signal state (mutated)."""
    sd = sg["sd"]; t0 = sg["t"]; wend = t0 + W
    ev = SC.choch_events(b5)
    cand = [k for k in range(len(ev["i"])) if ev["sd"][k] == sd and t0 - PRE <= ev["end"][k] <= wend and np.isfinite(ev["lo"][k]) and ev["hi"][k] > ev["lo"][k]]
    dead = set(sg.setdefault("dead", []))
    for k in cand:
        key = "%d:%d" % (sd, int(ev["end"][k]))
        if key in dead: continue
        zlo, zhi = float(ev["lo"][k]), float(ev["hi"][k]); ci = int(ev["i"][k]); cend = int(ev["end"][k])
        own = ST["setups"].get(key)
        if own and own != sg["sid"]:
            osg = ST["sigs"].get(own) or {}
            if osg.get("filled"): return dict(act="SKIP", reason="dup_setup", dup_of=own, event=key)
            if osg.get("accts") and now < osg.get("t", 0) + W: sg["last_reason"] = "dup_setup"; return dict(act="WAIT", why="dup_owner_pending", dup_of=own, event=key)
            ST["setups"].pop(key, None)   # owner's order expired/cancelled unfilled -> the setup is free again (backtest: first signal that FILLS owns it)
        sl, slsrc = SC.stop_level(b5, ci, sd, zlo, zhi, BUF, SWEEP_LB)
        lim = (zhi + TOLR) if sd == 1 else (zlo - TOLR); dep = max(1.0, zhi - zlo)
        lv = dict(event=key, choch_utc=now_iso(cend), ob_lo=round(zlo, 2), ob_hi=round(zhi, 2), limit=round(lim, 2), sl=round(sl, 2), sl_src=slsrc)
        # departure after max(CHoCH close, signal) on closed M1 bars, else live price
        j0 = max(cend, t0); m = b1["t"] >= j0
        hh, ll = b1["h"][m], b1["l"][m]; tt = b1["t"][m]
        away = (hh >= zhi + dep) if sd == 1 else (ll <= zlo - dep)
        if away.any(): tdep = int(tt[int(np.argmax(away))]) + 60; rest_h, rest_l = hh[int(np.argmax(away)) + 1:], ll[int(np.argmax(away)) + 1:]
        elif px is not None and ((sd == 1 and px >= zhi + dep) or (sd == -1 and px <= zlo - dep)): tdep = now; rest_h = rest_l = np.zeros(0)
        else:
            if now >= wend: dead.add(key); sg["dead"] = sorted(dead); continue
            return dict(act="WAIT", why="no_departure_yet", **lv)
        lv["departed_utc"] = now_iso(tdep)
        # OB broken (SL traded) after departure before any touch -> this event is dead (backtest 'ob_broken')
        touch = (rest_l <= lim) if sd == 1 else (rest_h >= lim); deadb = (rest_l <= sl) if sd == 1 else (rest_h >= sl)
        if deadb.any() and (not touch.any() or int(np.argmax(deadb)) < int(np.argmax(touch))): dead.add(key); sg["dead"] = sorted(dead); sg["last_reason"] = "ob_broken"; continue
        if px is not None and ((sd == 1 and px <= sl) or (sd == -1 and px >= sl)): dead.add(key); sg["dead"] = sorted(dead); sg["last_reason"] = "ob_broken"; continue
        if sd * (lim - sl) <= 0.05: dead.add(key); sg["dead"] = sorted(dead); sg["last_reason"] = "bad_sl"; continue
        if now >= wend: dead.add(key); sg["dead"] = sorted(dead); sg["last_reason"] = "no_retest"; continue
        dr = SC.dealing_range(b15, now, 3)
        if dr is None: return dict(act="WAIT", why="no_range", **lv)
        eq = (dr[0] + dr[1]) / 2; ext = dr[1] if sd == 1 else dr[0]
        lv.update(range_lo=round(dr[0], 2), range_hi=round(dr[1], 2), eq=round(eq, 2), tp1=round(eq, 2), tp2=round(ext, 2))
        why = ("not_discount" if sd == 1 else "not_premium") if ((sd == 1 and lim >= eq) or (sd == -1 and lim <= eq)) else \
              ("no_room" if (sd * (eq - lim) < MIN_ROOM or sd * (ext - lim) < MIN_ROOM) else None)
        if why:
            # backtest: the gate is judged at the fill; once price has come back to the limit with the gate failing, this event is skipped -> next event
            touched = touch.any() or (px is not None and ((sd == 1 and px <= lim) or (sd == -1 and px >= lim)))
            if touched: dead.add(key); sg["dead"] = sorted(dead); sg["last_reason"] = why; continue
            return dict(act="GATE", why=why, **lv)
        return dict(act="PLACE", **lv)
    if now >= wend: return dict(act="SKIP", reason=sg.get("last_reason") or ("no_choch" if not cand else "no_retest"))
    return dict(act="WAIT", why="no_choch_yet" if not cand else "events_dead")

# ------------------------------------------------------------------ orders (same VIP request channel as the copier, own tags)
def send(acct, login, action, side="", otype="", price=0.0, sl=0.0, tp=0.0, ticket="0", oexp=0, tag="S", sid="", lot=0.01):
    rid = uuid.uuid4().hex; sym = CP.bsym(acct, "XAUUSD")
    body = "\r\n".join(["ABXVP_ORDER_REQ_V1", rid, CP.CIDS[acct], login, CP.prof(acct)["server"], action, sym, side, otype, "%.2f" % lot, "%.2f" % price, "%.2f" % sl, "%.2f" % tp,
                        str(ticket), str(int(time.time()) + CP.REQ_TTL), str(int(oexp)), tag, "END"]) + "\r\n"
    rec = dict(kind="SMC_REQUEST", acct=acct, request_id=rid, signal=sid, action=action, sym=sym, side=side, type=otype, price=price, sl=sl, tp=tp, ticket=ticket, tag=tag, lot=lot)
    if LOG_ONLY: log(dict(rec, dry=True)); return dict(status="DRY", order="0")
    uid, gid = CP.owner(acct); F = CP.files(acct); tmp = F / ("ABXVP_ORDER_TMP_" + rid + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh: fh.write(body); fh.flush(); os.fsync(fh.fileno())
    os.chown(tmp, uid, gid); os.replace(tmp, F / ("ABXVP_ORDER_REQ_V1_" + rid + ".txt")); log(rec)
    dl = time.time() + CP.ACK_WAIT
    while time.time() < dl:
        time.sleep(0.5); a = CP.ack_of(acct, rid)
        if a: log(dict(kind="SMC_ACK", acct=acct, request_id=rid, signal=sid, action=action, tag=tag, **a)); return a
    log(dict(kind="SMC_ACK_TIMEOUT", acct=acct, request_id=rid, signal=sid)); return None
def size(acct, a, vp, sd, ent, sl):
    """-> (lot, legs, info). 1% equity over both legs; shared 2% exposure cap; margin; MIN_LOT_FLOOR fallback = one 0.01 leg."""
    sp = a["spec"]["XAUUSD"]; eq = a["equity"]; dist = abs(ent - sl); step = sp.get("vstep") or 0.01; vmin = max(sp.get("vmin") or 0.01, LMIN)
    cap = min(x for x in (vp.get("maxlot"), sp.get("vmax"), LMAX) if x)
    lot = math.floor(eq * RISK / (dist * CONTRACT * 2) / step + 1e-9) * step; info = dict(acct=acct, equity=eq, sl_dist=round(dist, 2), risk_pct=RISK, raw_lot=round(lot, 2))
    legs = 2
    if lot < vmin - 1e-9:   # 1% over two legs is below the broker minimum -> risk sizing would skip
        if FLOOR: lot, legs = vmin, 1; info.update(floor=True, floor_why="RISK_BELOW_MIN")
        else: info["decision"] = "SKIP_RISK_BELOW_MIN_LOT"; return None, 0, info
    lot = round(min(cap, max(vmin, lot)), 2)
    cur, ntk = CP.open_risk(acct, vp, "XAUUSD", "BUY" if sd == 1 else "SELL", eq); allow = EXPO_PCT * eq - cur
    info.update(expo_open=cur, expo_allow=round(allow, 2), expo_cap_pct=EXPO_PCT)
    if legs * lot * dist * CONTRACT > allow:
        l2 = math.floor(max(allow, 0) / (legs * dist * CONTRACT) / step + 1e-9) * step
        if l2 >= vmin - 1e-9: lot = round(l2, 2); info["expo_lot"] = lot
        elif FLOOR: lot, legs = round(vmin, 2), 1; info["floor"] = True; info["floor_why"] = info.get("floor_why", "") + ("+" if info.get("floor_why") else "") + "EXPOSURE_CAP"
        else: info["decision"] = "SKIP_EXPOSURE_CAP"; return None, 0, info
    mpl = vp.get("mpl", {}).get(CP.bsym(acct, "XAUUSD")); free = vp.get("free_margin")
    if mpl and free is not None:
        need = legs * lot * mpl; budget = free * MARGIN_USE; info.update(margin_need=round(need, 2), margin_budget=round(budget, 2))
        if need > budget:
            l2 = math.floor(budget / (legs * mpl) / step + 1e-9) * step
            if l2 >= vmin - 1e-9: lot = round(l2, 2)
            elif FLOOR and legs == 2 and vmin * mpl <= budget: lot, legs = round(vmin, 2), 1; info["floor"] = True; info["floor_why"] = "MARGIN"
            else: info["decision"] = "SKIP_MARGIN"; return None, 0, info
    room = CP.MAX_PER_ACCT - len(vp["orders"]) - len(vp["positions"])
    if room < legs:
        if room >= 1 and FLOOR: legs = 1; lot = round(vmin, 2); info["floor"] = True; info["floor_why"] = "EA_CAP"
        else: info["decision"] = "SKIP_EA_CAP_FULL"; return None, 0, info
    risk = legs * lot * dist * CONTRACT
    if info.get("floor") and FLOOR_MAX > 0 and risk > FLOOR_MAX * eq:   # David 21:53 SAST: floor trade risking > FLOOR_MAX_RISK_PCT of equity is skipped
        info.update(floor_skipped=True, floor_skip_reason="FLOOR_RISK_%.2f_USD_EXCEEDS_%.0f%%_OF_EQUITY_%.2f" % (risk, FLOOR_MAX * 100, FLOOR_MAX * eq), floor_risk_usd=round(risk, 2),
                    floor_max_risk_pct=FLOOR_MAX, decision="SKIP_FLOOR_MAX_RISK"); return None, 0, info
    info.update(lot=lot, legs=legs, risk_usd=round(risk, 2)); return lot, legs, info
def place(sg, lv, px_now):
    sd = sg["sd"]; side = "BUY" if sd == 1 else "SELL"; res = {}
    for acct in ACCTS:
        try:
            if CP.killed(acct): res[acct] = "SKIP_COPIER_KILL_FILE"; continue
            login = CP.crm_login(acct); a = CP.read_acct(acct); vp = CP.read_vp(acct)
            if not LOG_ONLY and not vp["enabled"]: res[acct] = "SKIP_EA_VP_NOT_ENABLED"; continue
            sp = a["spec"].get("XAUUSD")
            if not sp: res[acct] = "SKIP_NO_PRICE"; continue
            bid, ask = sp["bid"], sp["ask"]; lim = lv["limit"]; sl = lv["sl"]
            if (sd == 1 and bid <= sl) or (sd == -1 and ask >= sl): res[acct] = "SKIP_PRICE_THROUGH_SL"; continue
            # price already at/through the limit -> market (backtest: filled at the open when the bar opens through the limit)
            if (sd == 1 and ask <= lim) or (sd == -1 and bid >= lim): otype, ent = "MARKET", (ask if sd == 1 else bid)
            else: otype, ent = "LIMIT", lim
            lot, legs, info = size(acct, a, vp, sd, ent, sl); log(dict(kind="LOT_CALC", signal=sg["sid"], **info))
            if not lot:
                res[acct] = info.get("decision", "SKIP_SIZE")
                if info.get("floor_skipped"): log(dict(kind="SMC_FLOOR_SKIPPED", signal=sg["sid"], acct=acct, reason=info["floor_skip_reason"], floor_skipped=True))
                continue
            plan = [(TAG1, lv["tp1"]), (TAG2, lv["tp2"])][:legs]
            got = []
            for tag, tp in plan:
                ak = send(acct, login, "OPEN", side, otype, ent, sl, tp, "0", sg["t"] + W, tag, sg["sid"], lot)
                got.append(dict(tag=tag, tp=tp, status=(ak or {}).get("status", "TIMEOUT"), reason=(ak or {}).get("reason"), order=(ak or {}).get("order"), price=(ak or {}).get("price")))
            sg.setdefault("accts", {})[acct] = dict(legs=got, type=otype, entry=ent, lot=lot, floor=bool(info.get("floor")), be_done=False)
            res[acct] = "PLACED_%s_%d_LEG%s%s" % (otype, sum(1 for g in got if g["status"] in ("FILLED", "PLACED", "DRY")), "S" if legs > 1 else "", "_FLOOR" if info.get("floor") else "")
        except CP.Refuse as ex: res[acct] = "REFUSED_" + str(ex)
        except Exception as ex: res[acct] = "ERROR_%s:%s" % (type(ex).__name__, str(ex)[:120])
    return res
def live_rows(acct, vp, sg):
    ac = sg.get("accts", {}).get(acct) or {}; out = []
    for g in ac.get("legs", []):
        o = g.get("order")
        if not o or o == "0": continue
        p = next((r for r in vp["positions"] if r["ident"] == o or r["ticket"] == o), None)
        if p: g["seen_pos"] = True; out.append((g, "pos", p)); continue
        r = next((r for r in vp["orders"] if r["ticket"] == o), None)
        if r: out.append((g, "ord", r))
    return out
def cancel_pendings(sg, why):
    for acct in list(sg.get("accts", {})):
        try:
            vp = CP.read_vp(acct); login = None
            for g, kind, row in live_rows(acct, vp, sg):
                if kind != "ord": continue
                login = login or CP.crm_login(acct)
                ak = send(acct, login, "CANCEL", ticket=row["ticket"], tag=g["tag"], sid=sg["sid"]); log(dict(kind="SMC_CANCEL", signal=sg["sid"], acct=acct, tag=g["tag"], ticket=row["ticket"], why=why, status=(ak or {}).get("status")))
        except Exception as ex: log(dict(kind="SMC_ERROR", where="cancel", acct=acct, err=str(ex)[:200]))
def manage(sg):
    """Placed signal: detect fills, BE on the TP2 leg after the TP1 leg closes (in profit), done when nothing is left."""
    alive = False
    for acct, ac in list(sg.get("accts", {}).items()):
        try:
            vp = CP.read_vp(acct); a = CP.read_acct(acct); rows = live_rows(acct, vp, sg)
            if rows: alive = True
            if any(k == "pos" for _, k, _ in rows) and not sg.get("filled"): sg["filled"] = now_iso(); log(dict(kind="SMC_FILLED", signal=sg["sid"], acct=acct))
            g1 = next((g for g in ac["legs"] if g["tag"] == TAG1), None); pos2 = [(g, r) for g, k, r in rows if k == "pos" and g["tag"] == TAG2]
            if g1 and g1.get("seen_pos") and not any(g is g1 for g, _, _ in rows) and pos2 and not ac.get("be_done"):
                sp = a["spec"]["XAUUSD"]; buy = sg["sd"] == 1
                for g, r in pos2:
                    op = r["price"]; ok = (sp["bid"] > op) if buy else (sp["ask"] < op)
                    if ok and abs(r["sl"] - op) > 1e-6:
                        ak = send(acct, CP.crm_login(acct), "SLTP", sl=op, tp=r["tp"], ticket=r["ticket"], tag=g["tag"], sid=sg["sid"])
                        log(dict(kind="SMC_BE_AFTER_TP1", signal=sg["sid"], acct=acct, ticket=r["ticket"], sl=op, status=(ak or {}).get("status")))
                ac["be_done"] = True
        except CP.Refuse: alive = True
        except Exception as ex: alive = True; log(dict(kind="SMC_ERROR", where="manage", acct=acct, err=str(ex)[:200]))
    return alive

# ------------------------------------------------------------------ signal intake (copier's signals.jsonl, XAUUSD FXTV/PAT only)
def new_signals():
    out = []
    try:
        with open(SIG_P) as fh:
            fh.seek(ST.get("sig_off", 0)); data = fh.read(); ST["sig_off"] = fh.tell()
    except FileNotFoundError: return out
    for line in data.splitlines():
        try: r = json.loads(line)
        except Exception: continue
        if r.get("symbol") != "XAUUSD" or r.get("side") not in ("BUY", "SELL") or not r.get("posted_utc"): continue
        if CP.fam(r.get("source", "")) not in SOURCES or str(r.get("decision", "")).startswith("EDIT_IGNORED"): continue
        out.append(dict(sid=r["signal"], src=r.get("source"), t=int(dt.datetime.fromisoformat(r["posted_utc"]).timestamp()), sd=1 if r["side"] == "BUY" else -1,
                        channel_decision=r.get("decision") if isinstance(r.get("decision"), str) else "COPIER_PLACED_OR_ROUTED"))
    return out
def release(sg, why):
    ev = (sg.get("levels") or {}).get("event")
    if ev and ST["setups"].get(ev) == sg["sid"]: ST["setups"].pop(ev, None)
    log(dict(kind="SMC_RELEASE", signal=sg["sid"], event=ev, why=why))
def dry_fill(sg, b1):
    """LOG_ONLY: a placed limit counts as filled when a closed M1 bar after placement trades through the limit (market orders fill at once)."""
    lv = sg.get("levels") or {}; t0 = sg.get("placed_t", 0)
    if lv.get("otype") == "MARKET": return True
    m = (b1["t"] >= t0 // 60 * 60) & (b1["t"] < sg["t"] + W)
    return bool(((b1["l"][m] <= lv["limit"]) if sg["sd"] == 1 else (b1["h"][m] >= lv["limit"])).any())
def finish(sg, decision, **kw):
    sg["done"] = decision; sg["done_t"] = now_iso()
    log(dict(kind="SMC_DECISION", signal=sg["sid"], source=sg["src"], side="BUY" if sg["sd"] == 1 else "SELL", posted_utc=now_iso(sg["t"]), decision=decision, **kw))
def step(now, px):
    t_feed = None
    try: feed, t_feed = refresh_bars()
    except Exception as ex: return dict(error="feed:" + str(ex)[:150])
    for s in new_signals():
        if s["sid"] in ST["sigs"]: continue
        if now - s["t"] > W: ST["sigs"][s["sid"]] = dict(s, done="SKIP_TOO_OLD_AT_START"); log(dict(kind="SMC_DECISION", signal=s["sid"], decision="SKIP_TOO_OLD_AT_START", posted_utc=now_iso(s["t"]))); continue
        ST["sigs"][s["sid"]] = s; log(dict(kind="SMC_SIGNAL", signal=s["sid"], source=s["src"], side="BUY" if s["sd"] == 1 else "SELL", posted_utc=now_iso(s["t"]), window_end_utc=now_iso(s["t"] + W)))
    b5 = arr("m5", now, 300); b15 = arr("m15", now, 900); b1 = arr("m1", now, 60)
    process(now, px, b5, b15, b1)
    return dict(feed=feed, feed_t=now_iso(t_feed))
def process(now, px, b5, b15, b1, news=None):
    killed = KILL.exists(); nb = (CP.news_block(now) if CP.NEWS_ON else None) if news is None else (news or None)
    for sid, sg in sorted(ST["sigs"].items(), key=lambda kv: kv[1]["t"]):
        if sg.get("done") and not sg.get("accts"): continue
        if sg.get("accts") and not sg.get("filled") and now < sg["t"] + W:
            if LOG_ONLY and dry_fill(sg, b1): sg["filled"] = now_iso(); log(dict(kind="SMC_FILLED", signal=sid, dry=True, limit=sg["levels"]["limit"]))
            else:
                # pending re-gate: backtest judges premium/discount at the fill -> while unfilled, re-check with the current range
                a2 = evaluate(sg, now, px, b5, b15, b1)
                if a2["act"] == "GATE" and a2.get("event") == sg["levels"]["event"]:
                    if not LOG_ONLY: cancel_pendings(sg, "REGATE:" + a2["why"])
                    release(sg, "REGATE:" + a2["why"]); log(dict(kind="SMC_REGATE_CANCEL", signal=sid, why=a2["why"], range_lo=a2.get("range_lo"), range_hi=a2.get("range_hi"), limit=a2.get("limit")))
                    for k in ("accts", "levels", "done", "placed", "placed_t"): sg.pop(k, None)
                    sg["last_wait"] = a2["why"]; sg["last_reason"] = a2["why"]; continue
        if sg.get("accts"):
            if killed or nb:
                if any(g.get("order") not in (None, "0") for ac in sg["accts"].values() for g in ac["legs"]) and not sg.get("filled"): cancel_pendings(sg, "KILL" if killed else "NEWS:" + nb["title"])
            alive = manage(sg) if not LOG_ONLY else (now < sg["t"] + W)
            if not alive and not sg.get("closed"):
                sg["closed"] = now_iso(); log(dict(kind="SMC_CLOSED_OR_EXPIRED", signal=sid, filled=sg.get("filled")))
                if not sg.get("filled"): release(sg, "EXPIRED_UNFILLED")
                if not sg.get("done"): finish(sg, "TAKEN_" + ("FILLED" if sg.get("filled") else "EXPIRED_UNFILLED"))
            continue
        act = evaluate(sg, now, px, b5, b15, b1)
        if act["act"] == "SKIP": finish(sg, "SKIP_" + act["reason"], **{k: v for k, v in act.items() if k not in ("act", "reason")}); continue
        if act["act"] in ("WAIT", "GATE"):
            if sg.get("last_wait") != act.get("why"): sg["last_wait"] = act.get("why"); log(dict(kind="SMC_WAIT", signal=sid, **{k: v for k, v in act.items() if k != "act"}))
            if act["act"] == "GATE": sg["last_reason"] = act["why"]
            continue
        if not SMC_BOT: continue
        if killed:
            if sg.get("last_wait") != "kill": sg["last_wait"] = "kill"; log(dict(kind="SMC_WAIT", signal=sid, why="KILL_FILE", **act))
            continue
        if nb:
            if sg.get("last_wait") != "news": sg["last_wait"] = "news"; log(dict(kind="SMC_WAIT", signal=sid, why="NEWS_WINDOW", news=nb["title"], **act))
            continue
        ST["setups"][act["event"]] = sid
        sg["levels"] = {k: v for k, v in act.items() if k != "act"}; sg["placed"] = now_iso(now); sg["placed_t"] = now
        sg["levels"]["otype"] = "MARKET" if px is not None and ((sg["sd"] == 1 and px <= act["limit"]) or (sg["sd"] == -1 and px >= act["limit"])) else "LIMIT"
        res = place(sg, act, px)
        finish(sg, "TAKEN", levels=sg["levels"], accounts=res, log_only=LOG_ONLY)
        if LOG_ONLY: sg["accts"] = {a: dict(legs=[], dry=True) for a in (ACCTS or ["dry"])}
def write_status(extra):
    act = {s: dict(side="BUY" if g["sd"] == 1 else "SELL", posted=now_iso(g["t"]), state=g.get("done") or g.get("last_wait") or "watching", levels=g.get("levels"))
           for s, g in ST["sigs"].items() if time.time() - g["t"] < W + 3600}
    s = dict(t=now_iso(), enabled=SMC_BOT, log_only=LOG_ONLY, kill_file=KILL.exists(), accounts=ACCTS, feed_accounts=FEED, risk_pct=RISK, lot=[LMIN, LMAX], window_sec=W, tol=TOLR,
             sl_rule="swept extreme + %.1f (impulse fallback)" % BUF, tags=[TAG1, TAG2], min_lot_floor=FLOOR, floor_max_risk_pct=FLOOR_MAX, exposure_cap_pct=EXPO_PCT, news=CP.NEWS_ON, signals=act, **extra)
    tmp = ROOT / "smc_status.tmp"; tmp.write_text(json.dumps(s, indent=1, default=str)); os.replace(tmp, ROOT / "smc_status.json")
def live_px():
    for acct in FEED:
        try:
            sp = CP.read_acct(acct)["spec"]["XAUUSD"]; return (sp["bid"] + sp["ask"]) / 2
        except Exception: pass
    return None
def main():
    log(dict(kind="SMC_START", enabled=SMC_BOT, log_only=LOG_ONLY, accounts=ACCTS, feed=FEED, floor=FLOOR))
    if not ST.get("started"): ST["started"] = now_iso()
    while True:
        try:
            info = step(int(time.time()), live_px()); save_state(); write_status(info)
        except Exception as ex: log(dict(kind="SMC_ERROR", where="loop", err="%s:%s" % (type(ex).__name__, str(ex)[:200])))
        time.sleep(LOOP)
if __name__ == "__main__":
    main()
