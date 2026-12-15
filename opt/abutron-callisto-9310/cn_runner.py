#!/usr/bin/python3
"""ABUTRON CN bot: Callisto/Nick M5 CHoCH-retest system on IC Markets DEMO ••••9310, XAUUSD only (David 7 Dec 2026 t358u "put it on ic markets").

Rules (= /workspace/callisto/bt/presenter.py, best-matching unfiltered variant n=5, W=12, buf=0.5, London/NY session):
  * M5 fractal pivots (5 bars each side, confirmed 5 bars later). SELL CHoCH: internal higher-high (last swing high > previous)
    and an M5 body close below the last swing low (first close through it). BUY mirror (internal lower-low + close above last swing high).
  * Session: CHoCH bar start (server time) hour in [09,22) (London+NY). H1/H4 trend and M1 FVG->IFVG flags are LOGGED only.
  * Entry: LIMIT at the broken level (the retest), valid 12 M5 bars; cancelled if price trades through the stop first (EA).
  * Stop: beyond the internal swing extreme + 0.5 x ATR14(M5). Skip if stop distance < $0.50 or > CN_MAX_STOP_USD ($30), or if all open
    stop risk on the account incl. the 2 new legs would exceed CN_OWNER_RISK_MAX_PCT (15 %) of equity (owner-risk publisher line is 20 %).
  * Management with 0.01 lots (no partials possible at the 0.01 minimum): two 0.01 legs per setup.
      leg A: TP = entry +/- $2 (TP1, "20 pips");  leg B: TP = entry +/- $8 (TP4), SL -> break-even once +$2 is reached (EA).
    One re-entry of both legs at the same zone after a BE stop-out, while the zone is still valid (<= 36 M5 bars after the CHoCH).
  * Max 2 CN orders/positions (one setup) at a time; own magic <num>, own request/ack files (ABXCN_*). Research OS ignores this magic.
Gates: CRM row IC Markets/DEMO/ICMarketsSC-Demo/CONNECTED (read-only), portal switch desired+effective ON, EA guard OK/DEMO, fresh files,
EA v1.03 CN state present, kill switch absent (/etc/abutron/callisto-9310.kill or CN_ENABLED!=1). Never touches other magics.
"""
import datetime as dt, json, os, sqlite3, sys, time, uuid, csv
from pathlib import Path

SERVER = "ICMarketsSC-Demo"
CRM_DB = "/var/lib/apex-signup/accounts.sqlite3"
CID = os.environ.get("CN_CID", "")
ROOT = Path(os.environ.get("CN_ROOT", "/var/lib/abutron-callisto-9310"))
FILES = Path("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files" % CID)
KILL = Path(os.environ.get("CN_KILL_FILE", "/etc/abutron/callisto-9310.kill"))
SYM = "XAUUSD"
MAGIC = int(os.environ.get("CN_MAGIC", "<num>"))
N = int(os.environ.get("CN_PIVOT_N", "5")); W = int(os.environ.get("CN_RETEST_BARS", "12")); BUF = float(os.environ.get("CN_STOP_BUF_ATR", "0.5"))
TP1 = float(os.environ.get("CN_TP1_USD", "2.0")); TPB = float(os.environ.get("CN_TP_RUNNER_USD", "8.0"))
LOT = float(os.environ.get("CN_LOT", "0.01")); MIN_STOP = float(os.environ.get("CN_MIN_STOP_USD", "0.5")); MAX_STOP = float(os.environ.get("CN_MAX_STOP_USD", "15"))
SESS = (int(os.environ.get("CN_SESSION_START_H", "9")), int(os.environ.get("CN_SESSION_END_H", "22")))
OWNER_RISK_MAX = float(os.environ.get("CN_OWNER_RISK_MAX_PCT", "15")) / 100.0   # all open stop risk on 9310 incl. the new 2 legs (owner-risk publisher line is 20 %)
REENTRY_BARS = int(os.environ.get("CN_REENTRY_MAX_BARS", "36")); REENTRY_ON = os.environ.get("CN_REENTRY", "0") == "1"
LEG_TPS = [float(x) for x in os.environ.get("CN_LEG_TPS_USD", "4,5,30").split(",") if x.strip()]   # one 0.01 leg per TP
FIXED_SL = float(os.environ.get("CN_FIXED_SL_USD", "16"))   # fixed SL distance from the actual entry; 0 = old structural stop
NLEG = len(LEG_TPS); TREND_GATE = int(os.environ.get("CN_TREND_GATE", "1"))   # 1 = tested variant trend=1: last completed H4 bar close vs EMA50 + EMA50 slope must agree with side
REQ_TTL = 45; ACK_WAIT = 15
DRY = os.environ.get("CN_DRY", "0") == "1"

def now_iso(t=None): return dt.datetime.fromtimestamp(time.time() if t is None else t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def jlog(name, rec):
    p = ROOT / name
    if p.exists() and p.stat().st_size > 20_000_000: os.replace(p, p.with_suffix(p.suffix + ".1"))
    with open(p, "a") as fh: fh.write(json.dumps(dict(rec, ts_utc=now_iso()), default=str) + "\n")
def wjson(p, body):
    tmp = p.with_name(p.name + ".tmp"); tmp.write_text(json.dumps(body, indent=1, default=str, sort_keys=True)); os.replace(tmp, p)
class Refuse(Exception): pass

def crm():
    if len(CID) != 32: raise Refuse("CID_NOT_PINNED")
    with sqlite3.connect("file:%s?mode=ro" % CRM_DB, uri=True, timeout=5) as db:
        db.execute("PRAGMA query_only=ON")
        row = db.execute("SELECT c.broker,c.environment,c.broker_server,c.status,c.account_reference,c.worker_binding,a.status FROM apex_mt5_connections c JOIN accounts a ON a.id=c.account_id WHERE c.id=?", (CID,)).fetchone()
        sw = db.execute("SELECT desired_enabled,effective_enabled FROM apex_trade_controls WHERE connection_id=?", (CID,)).fetchone()
    if row is None: raise Refuse("CRM_CONNECTION_MISSING")
    if row[0] != "IC Markets" or row[1] != "DEMO" or row[2] != SERVER: raise Refuse("CRM_NOT_IC_DEMO")
    if row[3] != "CONNECTED" or not row[5] or row[6] != "approved": raise Refuse("CRM_NOT_CONNECTED")
    return str(row[4]), bool(sw and sw[0] == 1 and sw[1] == 1)

def lines(p, schema, max_age):
    ln = p.read_text(errors="replace").replace("\r", "").split("\n")
    while ln and ln[-1] == "": ln.pop()
    if len(ln) < 5 or ln[0] != schema or ln[1] != CID or not ln[-1].startswith("END\t"): raise Refuse(schema + "_HEADER")
    if int(ln[-1].split("\t")[1]) != len(ln) - 5: raise Refuse(schema + "_COUNT")
    gmt, off = int(ln[2]), int(ln[3]); age = time.time() - gmt
    if not -5 <= age <= max_age: raise Refuse(schema + "_STALE:%d" % age)
    return gmt, int(round(off / 1800.0)) * 1800, [x.split("\t") for x in ln[4:-1]]

def read_account():
    gmt, off, rows = lines(FILES / "ABXIC_TRADE_ACCOUNT_V1.txt", "ABXIC_TRADE_ACCOUNT_V1", 30)
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("GUARD") != "OK": raise Refuse("EA_GUARD_" + str(kv.get("GUARD")))
    if kv.get("SERVER") != SERVER or kv.get("TRADE_MODE") != "DEMO": raise Refuse("ACCOUNT_NOT_IC_DEMO")
    if int(kv["MAGIC"]) == MAGIC: raise Refuse("CN_MAGIC_EQUALS_ROS_MAGIC")
    deals = [dict(ticket=r[1], t=int(r[2]), sym=r[3], type=int(r[4]), entry=int(r[5]), vol=float(r[6]), price=float(r[7]),
                  net=float(r[8]) + float(r[9]) + float(r[10]) + float(r[11]), magic=int(r[12]), pos=r[13], order=r[14])
             for r in rows if r[0] == "DEAL" and len(r) == 15]
    pr = [r for r in rows if r[0] == "PRISK" and len(r) == 4]
    # TG VIP copier (David 8 Dec 2026 12:22 SAST): stop risk of positions with magics in CN_IGNORE_RISK_MAGICS (separate strategy) is not counted.
    _ign = {x for x in os.environ.get("CN_IGNORE_RISK_MAGICS", "").replace(",", " ").split() if x.isdigit()}
    if _ign:
        _drop = {r[1] for r in rows if r[0] == "POS" and len(r) == 12 and r[9] in _ign}
        pr = [r for r in pr if r[1] not in _drop]
    open_risk = sum(float(r[2]) for r in pr) if pr and all(r[3] == "1" for r in pr) else (0.0 if not pr else None)
    spec = next((r for r in rows if r[0] == "SPEC" and r[1] == SYM and len(r) == 18), None)
    if spec is None or float(spec[12]) <= 0: raise Refuse("NO_XAU_SPEC")
    return dict(gmt=gmt, off=off, equity=float(kv["EQUITY"]), balance=float(kv["BALANCE"]), ros_magic=int(kv["MAGIC"]), deals=deals,
                bid=float(spec[12]), ask=float(spec[13]), vmin=float(spec[7]), open_risk=open_risk, algo=(kv.get("TERM_TRADE_ALLOWED"), kv.get("ACCT_TRADE_EXPERT")))

def read_cn_state():
    p = FILES / "ABXCN_STATE_V1.txt"
    if not p.exists():
        if DRY: return dict(enabled=False, killed=False, version="missing(dry)", orders=[], positions=[])
        raise Refuse("EA_CN_STATE_MISSING(EA<1.03?)")
    gmt, off, rows = lines(p, "ABXCN_STATE_V1", 30)
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("CN_MAGIC_DISTINCT") != "1": raise Refuse("EA_CN_MAGIC_NOT_DISTINCT")
    ords = [dict(ticket=r[1], type=int(r[2]), price=float(r[3]), sl=float(r[4]), tp=float(r[5]), vol=float(r[6]), comment=r[7] if len(r) > 7 else "") for r in rows if r[0] == "ORD"]
    pos = [dict(ticket=r[1], type=int(r[2]), price=float(r[3]), sl=float(r[4]), tp=float(r[5]), vol=float(r[6]), profit=float(r[7]), pos=r[8], comment=r[9] if len(r) > 9 else "") for r in rows if r[0] == "POS"]
    return dict(enabled=kv.get("ENABLED") == "1", killed=kv.get("KILLED") == "1", version=kv.get("VERSION"), orders=ords, positions=pos)

def read_bars():
    gmt, off, rows = lines(FILES / "ABXIC_TRADE_BARS_V1.txt", "ABXIC_TRADE_BARS_V1", 45)
    out = {}
    for r in rows:
        if r[0] == "BAR" and len(r) == 9 and r[1] == SYM:
            out.setdefault(r[2], []).append((int(r[3]), float(r[4]), float(r[5]), float(r[6]), float(r[7])))
    for k in out: out[k].sort()
    return gmt, off, out

# ------------------------------------------------------------------ signal engine (pure python port of presenter.gen)
def atr14(H, L, C):
    a = [None] * len(C); s = 0.0; tr = []
    for i in range(len(C)):
        t = H[i] - L[i] if i == 0 else max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1])); tr.append(t); s += t
        if i >= 14: s -= tr[i - 14]
        if i >= 13: a[i] = s / 14
    return a
def gen(bars, n=N, buf=BUF):
    T = [b[0] for b in bars]; O = [b[1] for b in bars]; H = [b[2] for b in bars]; L = [b[3] for b in bars]; C = [b[4] for b in bars]
    atr = atr14(H, L, C); out = []; lastPH = prevPH = lastPL = prevPL = None; firedS = firedB = None; dbg = {}
    for k in range(2 * n + 1, len(C)):
        i = k - n
        hi = all(H[i] > H[i - j] and H[i] >= H[i + j] for j in range(1, n + 1))
        lo = all(L[i] < L[i - j] and L[i] <= L[i + j] for j in range(1, n + 1))
        if hi: prevPH, lastPH = lastPH, H[i]
        if lo: prevPL, lastPL = lastPL, L[i]
        a = atr[k]; dbg[k] = (lastPH, prevPH, lastPL, prevPL, a)
        if a is None or lastPH is None or prevPH is None or lastPL is None: continue
        if lastPH > prevPH and C[k] < lastPL and C[k - 1] >= lastPL and firedS != lastPL:
            firedS = lastPL; out.append(dict(k=k, t=T[k], side="SELL", level=lastPL, stop=lastPH + buf * a, atr=a))
        if prevPL is not None and lastPL < prevPL and C[k] > lastPH and C[k - 1] <= lastPH and firedB != lastPH:
            firedB = lastPH; out.append(dict(k=k, t=T[k], side="BUY", level=lastPH, stop=lastPL - buf * a, atr=a))
    return out, dbg
def ema(x, n):
    e = []; a = 2 / (n + 1)
    for v in x: e.append(v if not e else e[-1] + a * (v - e[-1]))
    return e
def htf_dir(bars):   # +1/-1/0: close vs EMA50 and EMA50 rising/falling over 5 bars (last completed bar)
    if len(bars) < 60: return 0
    c = [b[4] for b in bars[:-1]]; e = ema(c, 50)
    if c[-1] > e[-1] and e[-1] > e[-6]: return 1
    if c[-1] < e[-1] and e[-1] < e[-6]: return -1
    return 0
def m1_ifvg(m1, side, look=30):
    """True if within the last `look` closed M1 bars an FVG against `side` was inverted (closed through): SELL -> a bullish FVG
    (low[i] > high[i-2]) later closed below high[i-2]; BUY mirror."""
    b = m1[-look - 1:-1] if len(m1) > look + 1 else m1[:-1]
    for i in range(2, len(b)):
        if side == "SELL" and b[i][3] > b[i - 2][2] and any(x[4] < b[i - 2][2] for x in b[i + 1:]): return True
        if side == "BUY" and b[i][2] < b[i - 2][3] and any(x[4] > b[i - 2][3] for x in b[i + 1:]): return True
    return False

# ------------------------------------------------------------------ order requests (ABXCN_ORDER_REQ_V1, EA v1.03 CN channel)
def acks():
    out = {}
    for p in FILES.glob("ABXCN_ORDER_ACK_V1_*.txt"):
        x = p.read_text(errors="replace").replace("\r", "").split("\n")
        if len(x) >= 10 and x[0] == "ABXCN_ORDER_ACK_V1":
            out[x[1]] = dict(status=x[2], reason=x[3], retcode=x[4], order=x[5], deal=x[6], price=x[7], vol=x[8], t=x[9])
    return out
def send(login, uid, gid, side, otype, price, sl, tp, oexp_gmt, tag, setup_id):
    rid = uuid.uuid4().hex
    body = "\r\n".join(["ABXCN_ORDER_REQ_V1", rid, CID, login, SERVER, SYM, side, otype, "%.2f" % LOT, "%.2f" % price, "%.2f" % sl, "%.2f" % tp,
                        str(int(time.time()) + REQ_TTL), str(int(oexp_gmt)), tag, "END"]) + "\r\n"
    rec = dict(kind="REQUEST", request_id=rid, setup_id=setup_id, side=side, type=otype, price=round(price, 2), sl=round(sl, 2), tp=round(tp, 2),
               lot=LOT, order_expiry_utc=now_iso(oexp_gmt), tag=tag, dry=DRY)
    if DRY:
        (ROOT / "dry").mkdir(exist_ok=True); (ROOT / "dry" / ("ABXCN_ORDER_REQ_V1_" + rid + ".txt")).write_text(body.replace(login, "<login>"))
        jlog("orders.jsonl", rec); return rid, dict(status="DRY")
    tmp = FILES / ("ABXCN_ORDER_TMP_" + rid + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh: fh.write(body); fh.flush(); os.fsync(fh.fileno())
    os.chown(tmp, uid, gid); os.replace(tmp, FILES / ("ABXCN_ORDER_REQ_V1_" + rid + ".txt"))
    jlog("orders.jsonl", rec)
    dl = time.time() + ACK_WAIT
    while time.time() < dl:
        time.sleep(0.5)
        a = acks().get(rid)
        if a: jlog("orders.jsonl", dict(kind="ACK", request_id=rid, setup_id=setup_id, **a)); return rid, a
    jlog("orders.jsonl", dict(kind="ACK_TIMEOUT", request_id=rid, setup_id=setup_id)); return rid, None
def put_flag(name, on, uid, gid):
    p = FILES / name
    if on and not p.exists():
        tmp = FILES / (name + ".tmp"); tmp.write_text(name.split(".")[0] + "\r\n"); os.chown(tmp, uid, gid); os.replace(tmp, p)
    if not on and p.exists(): p.unlink()

def place_setup(st, login, uid, gid, setup, acct, now_gmt, why):
    side = setup["side"]; lvl = setup["level"]; sl = setup["stop"]; sgn = 1 if side == "BUY" else -1
    oexp = now_gmt + W * 300
    mkt = (side == "BUY" and acct["ask"] <= lvl) or (side == "SELL" and acct["bid"] >= lvl)   # price already back at/through the level
    otype = "MARKET" if mkt else "LIMIT"
    ent = (acct["ask"] if side == "BUY" else acct["bid"]) if mkt else lvl
    if FIXED_SL > 0: sl = round(ent - sgn * FIXED_SL, 2)
    if mkt and ((side == "BUY" and acct["bid"] <= sl) or (side == "SELL" and acct["ask"] >= sl)):
        return [dict(decision="SKIP_ALREADY_THROUGH_STOP")]
    res = []
    for j, tpd in enumerate(LEG_TPS):
        tag = "ABCDEFGH"[j]
        rid, a = send(login, uid, gid, side, otype, ent, sl, round(ent + sgn * tpd, 2), oexp, tag, setup["id"])
        res.append(dict(tag=tag, request_id=rid, type=otype, ack=a))
    setup.setdefault("placements", []).append(dict(t=now_iso(), why=why, type=otype, entry=round(ent, 2), results=res))
    return res

def summarize(acct, st):
    """daily_summary.csv (SAST dates) from EA deal export (last ~4 days) + own logs; trades.csv of closed CN positions."""
    sast = lambda t_server: dt.datetime.fromtimestamp(t_server - acct["off"] + 7200, dt.timezone.utc).strftime("%Y-%m-%d")
    days = {}
    for d in acct["deals"]:
        if d["entry"] not in (1, 3): continue
        k = sast(d["t"]); row = days.setdefault(k, dict(date=k, cn_closed_deals=0, cn_wins=0, cn_net_usd=0.0, ros_closed_deals=0, ros_net_usd=0.0, other_net_usd=0.0))
        if d["magic"] == MAGIC:
            row["cn_closed_deals"] += 1; row["cn_net_usd"] += d["net"]; row["cn_wins"] += d["net"] > 0
        elif d["magic"] == acct["ros_magic"]: row["ros_closed_deals"] += 1; row["ros_net_usd"] += d["net"]
        else: row["other_net_usd"] += d["net"]
    cnt = st.setdefault("counts", {})
    p = ROOT / "daily_summary.csv"; old = {}
    if p.exists():
        for r in csv.DictReader(open(p)): old[r["date"]] = r
    for k, r in days.items():
        c = cnt.get(k, {}); r.update(signals=c.get("signals", 0), signals_in_session=c.get("signals_in_session", 0), setups_placed=c.get("setups_placed", 0),
                                     requests=c.get("requests", 0), rejects=c.get("rejects", 0))
        r = {kk: (round(v, 2) if isinstance(v, float) else v) for kk, v in r.items()}; old[k] = r
    for k, c in cnt.items():
        if k not in old: old[k] = dict(date=k, cn_closed_deals=0, cn_wins=0, cn_net_usd=0, ros_closed_deals=0, ros_net_usd=0, other_net_usd=0, **c)
        else: old[k].update(c)
    cols = ["date", "signals", "signals_in_session", "setups_placed", "requests", "rejects", "cn_closed_deals", "cn_wins", "cn_net_usd", "ros_closed_deals", "ros_net_usd", "other_net_usd"]
    with open(p.with_suffix(".tmp"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore"); w.writeheader()
        for k in sorted(old): w.writerow({c: old[k].get(c, 0) for c in cols})
    os.replace(p.with_suffix(".tmp"), p)
    # closed CN trades
    tp = ROOT / "trades.csv"; seen = set()
    if tp.exists(): seen = {r["deal"] for r in csv.DictReader(open(tp))}
    new = [d for d in acct["deals"] if d["magic"] == MAGIC and d["entry"] in (1, 3) and d["ticket"] not in seen]
    if new:
        hdr = not tp.exists()
        with open(tp, "a", newline="") as fh:
            w = csv.writer(fh)
            if hdr: w.writerow(["deal", "position", "close_time_sast", "type", "volume", "price", "net_usd"])
            for d in new: w.writerow([d["ticket"], d["pos"], dt.datetime.fromtimestamp(d["t"] - acct["off"] + 7200, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), d["type"], d["vol"], d["price"], round(d["net"], 2)])

def copy_events(st):
    p = FILES / "ABXCN_EVENTS_V1.log"
    if not p.exists(): return
    sz = p.stat().st_size; off = st.get("ev_off", 0)
    if sz < off: off = 0
    with open(p, "rb") as fh: fh.seek(off); data = fh.read()
    if data:
        with open(ROOT / "ea_events.log", "ab") as out: out.write(data)
    st["ev_off"] = off + len(data)

def run_pass():
    ROOT.mkdir(parents=True, exist_ok=True)
    stp = ROOT / "state.json"; st = json.loads(stp.read_text()) if stp.exists() else {}
    status = dict(checked_utc=now_iso(), mode="CN_CALLISTO_NICK_IC_DEMO_9310", dry=DRY, sent=0)
    killed = KILL.exists() or os.environ.get("CN_ENABLED", "0") != "1"
    status["kill_switch"] = killed
    login, switch = crm(); status["portal_switch_on"] = switch
    acct = read_account()
    if FILES.stat().st_uid == 0: raise Refuse("TERMINAL_FILES_OWNER_UNEXPECTED")
    uid, gid = FILES.stat().st_uid, FILES.stat().st_gid
    if not DRY:
        put_flag("ABXCN_KILL_V1.txt", killed, uid, gid); put_flag("ABXCN_ENABLE_V1.txt", not killed, uid, gid)
    cn = read_cn_state(); copy_events(st)
    gmt, off, bars = read_bars()
    m5 = bars.get("M5", []); now_srv = gmt + off
    closed = [b for b in m5 if b[0] + 300 <= now_srv]
    if len(closed) < 100: raise Refuse("M5_BARS_SHORT")
    status.update(equity=acct["equity"], cn_ea_version=cn["version"], cn_ea_enabled=cn["enabled"], cn_orders=len(cn["orders"]), cn_positions=len(cn["positions"]),
                  last_closed_m5_server=dt.datetime.fromtimestamp(closed[-1][0], dt.timezone.utc).strftime("%Y-%m-%d %H:%M"))
    sigs, dbg = gen(closed)
    last_done = st.get("last_bar", 0)
    new_bars = [i for i, b in enumerate(closed) if b[0] > last_done]
    if last_done == 0: new_bars = new_bars[-1:]       # first run: evaluate only the latest closed bar
    busy = len(cn["orders"]) + len(cn["positions"]) > 0
    sast_day = dt.datetime.fromtimestamp(time.time() + 7200, dt.timezone.utc).strftime("%Y-%m-%d")
    cnt = st.setdefault("counts", {}).setdefault(sast_day, {})
    h1d = htf_dir(bars.get("H1", [])); h4d = htf_dir(bars.get("H4", [])); d1d = htf_dir(bars.get("D1", []))
    for i in new_bars:
        b = closed[i]; d = dbg.get(i, (None,) * 5); hour = (b[0] // 3600) % 24
        sg = next((s for s in sigs if s["k"] == i), None)
        rec = dict(kind="BAR", bar_server=dt.datetime.fromtimestamp(b[0], dt.timezone.utc).strftime("%Y-%m-%d %H:%M"), o=b[1], h=b[2], l=b[3], c=b[4],
                   lastPH=d[0], prevPH=d[1], lastPL=d[2], prevPL=d[3], atr=round(d[4], 3) if d[4] else None, session=SESS[0] <= hour < SESS[1])
        if sg:
            sd = 1 if sg["side"] == "BUY" else -1
            flags = dict(session=rec["session"], h1_trend_agree=(h4d == sd), h4_trend_agree=(d1d == sd), h1_dir=h1d, h4_dir=h4d, d1_dir=d1d,
                         m1_ifvg_flip=m1_ifvg(bars.get("M1", []), sg["side"]), bar_age_s=int(now_srv - (b[0] + 300)))
            dist = abs(sg["level"] - sg["stop"])
            setup = dict(id=uuid.uuid4().hex[:12], side=sg["side"], level=round(sg["level"], 2), stop=round(sg["stop"], 2), choch_bar=b[0], atr=round(sg["atr"], 3), reentries=0, flags=flags)
            cnt["signals"] = cnt.get("signals", 0) + 1
            if flags["session"]: cnt["signals_in_session"] = cnt.get("signals_in_session", 0) + 1
            if not flags["session"]: dec = "SKIP_OUT_OF_SESSION"
            elif TREND_GATE == 1 and h4d != sd: dec = "SKIP_TREND_DISAGREE"
            elif flags["bar_age_s"] > 240: dec = "SKIP_STALE_SIGNAL"
            elif FIXED_SL <= 0 and dist < MIN_STOP: dec = "SKIP_STOP_TOO_TIGHT"
            elif FIXED_SL <= 0 and dist > MAX_STOP: dec = "SKIP_STOP_TOO_WIDE"
            elif busy: dec = "SKIP_BUSY_CN_OPEN"
            elif acct["open_risk"] is None: dec = "SKIP_OPEN_RISK_UNPROVEN"
            elif (acct["open_risk"] + NLEG * (FIXED_SL if FIXED_SL > 0 else dist) * LOT * 100) / acct["equity"] > OWNER_RISK_MAX: dec = "SKIP_OWNER_RISK_CAP"
            elif killed: dec = "KILL_SWITCH_NOT_SENT"
            elif not switch: dec = "SWITCH_OFF_NOT_SENT"
            elif not cn["enabled"] and not DRY: dec = "EA_CN_NOT_ENABLED_NOT_SENT"
            elif acct["algo"] != ("1", "1"): dec = "ALGO_TRADING_OFF_NOT_SENT"
            else: dec = "PLACE"
            rec.update(signal=dict(side=sg["side"], level=setup["level"], stop=setup["stop"], stop_dist=round(dist, 2), sl_used=round(sg["level"] - sd * FIXED_SL, 2) if FIXED_SL > 0 else setup["stop"],
                                   tps=[round(sg["level"] + sd * t, 2) for t in LEG_TPS]), flags=flags, decision=dec, setup_id=setup["id"])
            if dec == "PLACE":
                res = place_setup(st, login, uid, gid, setup, acct, gmt, "CHOCH")
                rec["placement"] = res; busy = True; st["setup"] = setup
                cnt["setups_placed"] = cnt.get("setups_placed", 0) + 1; cnt["requests"] = cnt.get("requests", 0) + len(res)
                cnt["rejects"] = cnt.get("rejects", 0) + sum(1 for r in res if not r.get("ack") or r["ack"].get("status") not in ("PLACED", "FILLED", "DRY"))
                status["sent"] += len(res)
        else:
            rec["decision"] = "NO_SIGNAL"
        jlog("decisions.jsonl", rec)
        st["last_bar"] = b[0]
    # re-entry at the same zone after a BE stop-out of leg B (once, zone still valid)
    su = st.get("setup")
    if REENTRY_ON and su and not busy and not killed and switch and su.get("reentries", 0) < 1 and su.get("placements"):
        bars_since = (closed[-1][0] - su["choch_bar"]) // 300
        last = su["placements"][-1]; ords = {str((r.get("ack") or {}).get("order")): r["tag"] for r in last["results"] if r.get("ack")}
        closes = [d for d in acct["deals"] if d["magic"] == MAGIC and d["entry"] in (1, 3) and d["pos"] in ords]
        b_close = [d for d in closes if ords.get(d["pos"]) == "B"]
        be_out = bool(b_close) and abs(b_close[-1]["price"] - last["entry"]) <= 0.35
        stop_hit = any((su["side"] == "BUY" and b[3] <= su["stop"]) or (su["side"] == "SELL" and b[2] >= su["stop"]) for b in closed if b[0] > su["choch_bar"])
        if be_out and bars_since <= REENTRY_BARS and not stop_hit:
            su["reentries"] = su.get("reentries", 0) + 1
            res = place_setup(st, login, uid, gid, su, acct, gmt, "REENTRY_AFTER_BE")
            jlog("decisions.jsonl", dict(kind="REENTRY", setup_id=su["id"], bars_since=bars_since, placement=res))
            cnt["requests"] = cnt.get("requests", 0) + len(res); status["sent"] += len(res)
    summarize(acct, st); wjson(stp, st)
    return status

def main():
    try:
        s = run_pass(); s["status"] = "OK"; code = 0
    except Refuse as e:
        s = dict(checked_utc=now_iso(), status="REFUSED", reason=str(e), sent=0); code = 0
    except Exception as e:  # noqa
        s = dict(checked_utc=now_iso(), status="ERROR", reason=type(e).__name__ + ":" + str(e)[:200], sent=0); code = 1
    ROOT.mkdir(parents=True, exist_ok=True); wjson(ROOT / "status.json", s)
    print(json.dumps(s, default=str)); return code

if __name__ == "__main__":
    sys.exit(main())
