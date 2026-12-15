#!/usr/bin/env python3
"""ABUTRON Telegram VIP signal copier (David 8 Dec 2026 12:22 SAST: "start making real trades now on demo for both ic market demo accounts").
READ-ONLY Telegram use: listens to two named channels only (never sends, joins, leaves, reacts, or reads other chats).
Parses NEW TRADE IDEA signals + follow-ups, logs them to /var/lib/abutron-tg/signals.jsonl, and (PLACE_ORDERS=1) places them on the
DEMO terminals listed in ACCOUNTS (IC Markets via EA v1.05+/FP Markets 0512 via AbutronFPVipCopierV1) through the VIP channel (ABXVP_* files, own magic, own cap VP_MAX=9).
 - one 0.01 leg per TP, each with the posted SL; market if price within MKT_TOL of entry or post says NOW, else LIMIT/STOP at entry, expiry 4h.
 - follow-ups on this copier's OWN positions/orders only: move SL to entry / to price, close, close TP n, cancel; auto-BE after TP1 leg closes in profit.
 - per-account kill switch: /etc/abutron/tg-copier-<acct>.kill (EA also cancels the VIP pendings and rejects new VIP requests).
DEMO only: refuses unless CRM row is IC Markets/DEMO/ICMarketsSC-Demo and the EA reports TRADE_MODE DEMO + GUARD OK. Live accounts are never touched.
"""
import asyncio, datetime as dt, json, math, os, re, sqlite3, sys, time, uuid
from pathlib import Path
sys.path.insert(0, "/opt/abutron-tg")
from tgparse import parse_signal, parse_followup, parse_pat_signal, parse_pat_followup, parse_double_lot

PLACE_ORDERS = os.environ.get("PLACE_ORDERS", "0") == "1"
ACCOUNTS = [a.strip() for a in os.environ.get("ACCOUNTS", "").split(",") if a.strip()]
CIDS = {a: os.environ.get("ACCT_%s_CID" % a, "") for a in ACCOUNTS}
VP_MAGIC = int(os.environ.get("VP_MAGIC", "<num>"))
LOT = float(os.environ.get("LOT", "0.01"))
KIND = {a: os.environ.get("ACCT_%s_KIND" % a, "IC").upper() for a in ACCOUNTS}   # IC | FP
LOTS = {a: float(os.environ.get("ACCT_%s_LOT" % a, LOT)) for a in ACCOUNTS}
LOTCAP = {a: float(os.environ.get("ACCT_%s_LOT_MAX" % a, "0") or 0) for a in ACCOUNTS}   # optional per-account max (0 = use LOT_MAX / EA max)
MAX_PER_ACCT = int(os.environ.get("MAX_PER_ACCT", "9"))
PEND_SEC = int(os.environ.get("PEND_SEC", "14400")); DEDUP_SEC = int(os.environ.get("DEDUP_SEC", "7200"))
TOL = {"XAUUSD": 0.5, "BTCUSD": 25.0, "EURUSD": 0.0003, "GBPUSD": 0.0003, "AUDUSD": 0.0003, "NZDUSD": 0.0003,
       "US30": 5.0, "USTEC": 3.0, "US500": 1.0, "DE40": 3.0, "XTIUSD": 0.05}
TSYM = set(TOL)
PROF = {"IC": dict(broker="IC Markets", server="ICMarketsSC-Demo", syms=set(TSYM), bmap={}),
        "FP": dict(broker="FP Markets", server="FPMarketsSC-Demo", syms={"XAUUSD"}, bmap={"XAUUSD": "XAUUSD.r"})}
def prof(acct): return PROF[KIND.get(acct, "IC")]
def bsym(acct, sym): return prof(acct)["bmap"].get(sym, sym)
AUTO_LOT = os.environ.get("AUTO_LOT", "0") == "1"; LOT_PER_EQUITY = float(os.environ.get("LOT_PER_EQUITY", "100"))
LOT_MIN = float(os.environ.get("LOT_MIN", "0.01")); LOT_MAX = float(os.environ.get("LOT_MAX", "1.00")); MARGIN_USE = float(os.environ.get("MARGIN_USE", "0.80"))
BE_AFTER_TP1 = os.environ.get("BE_AFTER_TP1", "0") == "1"   # David 15:19: no SL move at TP1
TRAIL_ON = os.environ.get("TRAIL_ENABLE", "1") == "1"; TRAIL_DIST = float(os.environ.get("TRAIL_DIST", "5.0"))
TRAIL_MIN_INT = float(os.environ.get("TRAIL_MIN_INTERVAL", "30")); TRAIL_STEP = float(os.environ.get("TRAIL_STEP", "0.5"))
TRAIL_SYMS = set(x for x in os.environ.get("TRAIL_SYMS", "XAUUSD").split(",") if x)
CRM_DB = "/var/lib/apex-signup/accounts.sqlite3"
ROOT = Path("/var/lib/abutron-tg"); ROOT.mkdir(parents=True, exist_ok=True)
SOURCES = {"fxtv_vip3": lambda t: "FXTV" in t and "VIP 3.0" in t, "fxtradingvision": lambda t: "FXTradingVision" in t,
           "pat": lambda t: " ".join(t.split()).upper() == "PRICE ACTION TRADER"}
# David 8 Dec 2026 16:19 SAST: second signal source PRICE ACTION TRADER ("pat"). PAT_PLACE=0 -> parse + log only; 1 -> copy like FXTV (same rules).
PAT_PLACE = os.environ.get("PAT_PLACE", "0") == "1"; PAT_CATCHUP_SEC = int(os.environ.get("PAT_CATCHUP_SEC", "0"))
FAMILY = {"fxtv_vip3": "fxtv", "fxtradingvision": "fxtv", "pat": "pat"}   # dedupe + channel follow-ups are scoped to the same family (source)
def fam(src): return FAMILY.get(src, src)
PAT_TAGS = "abcdefghij"; FXTV_TAGS = "ABCDEFGH"
# David 8 Dec 2026 16:52 SAST: "double the lot on the next signal when the 3.0 group says double lot".
# FXTV family only. A "double lot" post ARMS a one-shot flag; the next NEW trade idea from the FXTV family posted within DBL_WINDOW_SEC gets
# 2 orders per TP at the base auto-lot (EAs cap one order at 1.00), then the flag disarms. Both copies share the TP's leg tag, so every
# follow-up / auto-cancel / TP2 trail (which work per leg ticket or per tag) covers both copies. DBL_ENABLE=0 switches it off.
DBL_ENABLE = os.environ.get("DBL_ENABLE", "1") == "1"; DBL_WINDOW_SEC = int(os.environ.get("DBL_WINDOW_SEC", "900"))   # lowercase leg tags = PAT legs (visible in the broker comment: VIP<tag><expiry>)
def pat_pick(n, room):
    """All TPs if they fit, else 3 legs: TP1, middle (TP3 of 6), last (TP6 of 6)."""
    if room >= n: return list(range(n))
    idx = [0, (n + 1) // 2 - 1, n - 1] if n >= 3 else list(range(n))
    idx = sorted(set(idx)); return idx[:max(room, 0)]
REQ_TTL = 60; ACK_WAIT = 20
# David 8 Dec 2026 ~18:30 SAST "now that you know how we trade how can you improve the system" -> backtested upgrades (report: /workspace/telegram/upgrades/REPORT.md on the agent box).
# Each one is a single env flag; 0 = previous behaviour. XAUUSD only (other symbols keep the equity auto-lot).
#  RISK_LOT=1      lot per leg = equity*RISK_PCT / (|entry-SL| * contract * TP-legs), clamp [LOT_MIN, LOT_MAX]  (double lot: each copy gets this lot -> 2x risk)
#  EXPOSURE_CAP=1  summed SL risk of this copier's own open positions + pendings per direction <= EXPOSURE_CAP_PCT*equity (new signal shrinks lot, then legs, else SKIP_EXPOSURE_CAP)
#  NEWS_FILTER=1   no new entries and unfilled VIP pendings cancelled from NEWS_PAD_MIN before to NEWS_PAD_MIN after high-impact USD events (ForexFactory weekly JSON, refreshed every NEWS_REFRESH_SEC)
#  UPGRADES_LOG_ONLY=1  compute + log the upgrade decisions but place/cancel exactly as before (dry run)
RISK_LOT = os.environ.get("RISK_LOT", "0") == "1"; RISK_PCT = float(os.environ.get("RISK_PCT", "0.02"))
EXPO_CAP = os.environ.get("EXPOSURE_CAP", "0") == "1"; EXPO_CAP_PCT = float(os.environ.get("EXPOSURE_CAP_PCT", "0.02"))
XAU_CONTRACT = float(os.environ.get("XAU_CONTRACT", "100"))
# David 8 Dec 2026 20:29 SAST: MIN_LOT_FLOOR=1 -> when the 2% exposure cap (or risk sizing) would skip a signal, place ONE min-lot (0.01) leg at TP1 instead, if the margin fits MARGIN_USE.
MIN_LOT_FLOOR = os.environ.get("MIN_LOT_FLOOR", "0") == "1"
# David 8 Dec 2026 21:53 SAST: a min-lot-floor trade whose SL risk exceeds FLOOR_MAX_RISK_PCT of equity is skipped instead (logged floor_skipped).
FLOOR_MAX_RISK_PCT = float(os.environ.get("FLOOR_MAX_RISK_PCT", "0.10"))
NEWS_ON = os.environ.get("NEWS_FILTER", "0") == "1"; NEWS_PAD = int(float(os.environ.get("NEWS_PAD_MIN", "15")) * 60)
NEWS_URL = os.environ.get("NEWS_URL", "https://nfs.faireconomy.media/ff_calendar_thisweek.json"); NEWS_REFRESH = int(os.environ.get("NEWS_REFRESH_SEC", "21600"))
UPG_LOGONLY = os.environ.get("UPGRADES_LOG_ONLY", "0") == "1"
NEWS_RX = re.compile(r"non-?farm|\bnfp\b|\bcpi\b|\bppi\b|fomc|federal funds|retail sales|\bgdp\b|unemployment claims|jobless|powell|\bpce\b", re.I)
NEWS_STATIC = [("FOMC Statement", "2026-12-09T14:00:00-05:00"), ("FOMC Press Conference", "2026-12-09T14:30:00-05:00"), ("CPI", "2026-12-10T08:30:00-05:00"),
               ("Unemployment Claims", "2026-12-10T08:30:00-05:00"), ("PPI", "2026-12-15T08:30:00-05:00"), ("Retail Sales", "2026-12-16T08:30:00-05:00"),
               ("Unemployment Claims", "2026-12-17T08:30:00-05:00"), ("GDP", "2026-12-23T08:30:00-05:00"), ("Non-Farm Employment Change", "2027-01-08T08:30:00-05:00")]

def now_iso(t=None): return dt.datetime.fromtimestamp(t if t else time.time(), dt.timezone.utc).isoformat(timespec="seconds")
def jlog(name, rec):
    with open(ROOT / name, "a") as fh: fh.write(json.dumps(dict(rec, ts_utc=now_iso()), default=str, ensure_ascii=False) + "\n")
class Refuse(Exception): pass

STATE_P = ROOT / "copier_state.json"
def load_state():
    try: return json.loads(STATE_P.read_text())
    except Exception: return dict(signals={})
def save_state(st):
    tmp = STATE_P.with_suffix(".tmp"); tmp.write_text(json.dumps(st, default=str)); os.replace(tmp, STATE_P)
ST = load_state()

# ------------------------------------------------------------------ terminal files (read: account/state exports; write: VIP requests + flags)
def files(acct): return Path("/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files" % CIDS[acct])
def lines(p, schema, cid, max_age):
    ln = p.read_text(errors="replace").replace("\r", "").split("\n")
    while ln and ln[-1] == "": ln.pop()
    if len(ln) < 5 or ln[0] != schema or ln[1] != cid or not ln[-1].startswith("END\t"): raise Refuse(schema + "_HEADER")
    if int(ln[-1].split("\t")[1]) != len(ln) - 5: raise Refuse(schema + "_COUNT")
    age = time.time() - int(ln[2])
    if not -5 <= age <= max_age: raise Refuse(schema + "_STALE:%d" % age)
    return [x.split("\t") for x in ln[4:-1]]
def crm_login(acct):
    cid = CIDS[acct]
    if len(cid) != 32: raise Refuse("CID_NOT_PINNED")
    with sqlite3.connect("file:%s?mode=ro" % CRM_DB, uri=True, timeout=5) as db:
        db.execute("PRAGMA query_only=ON")
        row = db.execute("SELECT c.broker,c.environment,c.broker_server,c.status,c.account_reference,c.worker_binding,a.status FROM apex_mt5_connections c JOIN accounts a ON a.id=c.account_id WHERE c.id=?", (cid,)).fetchone()
    if row is None: raise Refuse("CRM_CONNECTION_MISSING")
    if row[0] != prof(acct)["broker"] or row[1] != "DEMO" or row[2] != prof(acct)["server"]: raise Refuse("CRM_NOT_%s_DEMO" % KIND.get(acct, "IC"))
    if row[3] != "CONNECTED" or not row[5] or row[6] != "approved": raise Refuse("CRM_NOT_CONNECTED")
    return str(row[4])
def read_acct(acct):
    if KIND.get(acct, "IC") == "FP":
        rows = lines(files(acct) / "ABXVP_STATE_V1.txt", "ABXVP_STATE_V1", CIDS[acct], 30)
        kv = {r[0]: r[1] for r in rows if len(r) == 2}
        if kv.get("GUARD") != "OK": raise Refuse("EA_GUARD_" + str(kv.get("GUARD")))
        if kv.get("SERVER") != prof(acct)["server"] or kv.get("TRADE_MODE") != "DEMO": raise Refuse("ACCOUNT_NOT_FP_DEMO")
        spec = {}
        for r in rows:
            if r[0] == "SPEC" and len(r) == 13 and float(r[3]) > 0:
                k = r[1].split(".")[0]; spec[k] = dict(bid=float(r[3]), ask=float(r[4]), digits=int(r[2]), stops=int(r[6]), point=float(r[12]), vmin=float(r[8]), vstep=float(r[9]), vmax=float(r[10]))
        return dict(equity=float(kv["EQUITY"]), balance=float(kv["BALANCE"]), spec=spec)
    rows = lines(files(acct) / "ABXIC_TRADE_ACCOUNT_V1.txt", "ABXIC_TRADE_ACCOUNT_V1", CIDS[acct], 30)
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("GUARD") != "OK": raise Refuse("EA_GUARD_" + str(kv.get("GUARD")))
    if kv.get("SERVER") != prof(acct)["server"] or kv.get("TRADE_MODE") != "DEMO": raise Refuse("ACCOUNT_NOT_IC_DEMO")
    spec = {r[1]: dict(bid=float(r[12]), ask=float(r[13]), digits=int(r[2]), stops=int(r[10]), point=float(r[3]), vmin=float(r[7]), vmax=float(r[8]), vstep=float(r[9])) for r in rows if r[0] == "SPEC" and len(r) == 18 and float(r[12]) > 0}
    return dict(equity=float(kv["EQUITY"]), balance=float(kv["BALANCE"]), spec=spec)
def read_vp(acct):
    rows = lines(files(acct) / "ABXVP_STATE_V1.txt", "ABXVP_STATE_V1", CIDS[acct], 30)
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("VP_MAGIC_DISTINCT") != "1": raise Refuse("EA_VP_MAGIC_NOT_DISTINCT")
    ords = [dict(ticket=r[1], sym=r[2], type=int(r[3]), price=float(r[4]), sl=float(r[5]), tp=float(r[6]), vol=float(r[7]), comment=r[8] if len(r) > 8 else "") for r in rows if r[0] == "ORD"]
    pos = [dict(ticket=r[1], sym=r[2], type=int(r[3]), price=float(r[4]), sl=float(r[5]), tp=float(r[6]), vol=float(r[7]), profit=float(r[8]), ident=r[9], comment=r[10] if len(r) > 10 else "") for r in rows if r[0] == "POS"]
    mpl = {r[1]: float(r[2]) for r in rows if r[0] == "MPL" and len(r) == 3}
    return dict(free_margin=float(kv["FREE_MARGIN"]) if kv.get("FREE_MARGIN") else None, maxlot=float(kv["MAXLOT"]) if kv.get("MAXLOT") else None, mpl=mpl, enabled=kv.get("ENABLED") == "1", killed=kv.get("KILLED") == "1", version=kv.get("VERSION"), orders=ords, positions=pos)
def owner(acct):
    st = files(acct).stat()
    if st.st_uid == 0: raise Refuse("TERMINAL_FILES_OWNER_UNEXPECTED")
    return st.st_uid, st.st_gid
def put_flag(acct, name, on):
    p = files(acct) / name; uid, gid = owner(acct)
    if on and not p.exists():
        tmp = files(acct) / (name + ".tmp"); tmp.write_text(name.split(".")[0] + "\r\n"); os.chown(tmp, uid, gid); os.replace(tmp, p)
    if not on and p.exists(): p.unlink()
def killed(acct): return Path("/etc/abutron/tg-copier-%s.kill" % acct).exists()
def sync_flags(acct):
    k = killed(acct) or not PLACE_ORDERS
    put_flag(acct, "ABXVP_KILL_V1.txt", killed(acct)); put_flag(acct, "ABXVP_ENABLE_V1.txt", not k)
def ack_of(acct, rid):
    p = files(acct) / ("ABXVP_ORDER_ACK_V1_" + rid + ".txt")
    if not p.exists(): return None
    x = p.read_text(errors="replace").replace("\r", "").split("\n")
    if len(x) >= 10 and x[0] == "ABXVP_ORDER_ACK_V1" and x[1] == rid:
        return dict(status=x[2], reason=x[3], retcode=x[4], order=x[5], deal=x[6], price=x[7], vol=x[8], t=x[9])
    return None
async def send(acct, login, action, sym, side="", otype="", price=0.0, sl=0.0, tp=0.0, ticket="0", oexp=0, tag="X", sid="", lot=None):
    rid = uuid.uuid4().hex; sym = bsym(acct, sym) if sym in prof(acct)["bmap"] else sym; dg = 2 if sym.split(".")[0] in ("XAUUSD", "BTCUSD", "US30", "USTEC", "US500", "DE40", "XTIUSD") else 5
    f = "%%.%df" % dg
    body = "\r\n".join(["ABXVP_ORDER_REQ_V1", rid, CIDS[acct], login, prof(acct)["server"], action, sym, side, otype, "%.2f" % (lot if lot else LOTS[acct]), f % price, f % sl, f % tp,
                        str(ticket), str(int(time.time()) + REQ_TTL), str(int(oexp)), tag, "END"]) + "\r\n"
    rec = dict(kind="REQUEST", acct=acct, request_id=rid, signal=sid, action=action, sym=sym, side=side, type=otype, price=price, sl=sl, tp=tp, ticket=ticket, tag=tag)
    if not PLACE_ORDERS: jlog("orders.jsonl", dict(rec, dry=True)); return rid, dict(status="DRY")
    uid, gid = owner(acct); F = files(acct)
    tmp = F / ("ABXVP_ORDER_TMP_" + rid + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh: fh.write(body); fh.flush(); os.fsync(fh.fileno())
    os.chown(tmp, uid, gid); os.replace(tmp, F / ("ABXVP_ORDER_REQ_V1_" + rid + ".txt"))
    jlog("orders.jsonl", rec)
    dl = time.time() + ACK_WAIT
    while time.time() < dl:
        await asyncio.sleep(0.5)
        a = ack_of(acct, rid)
        if a: jlog("orders.jsonl", dict(kind="ACK", acct=acct, request_id=rid, signal=sid, action=action, tag=tag, **a)); return rid, a
    jlog("orders.jsonl", dict(kind="ACK_TIMEOUT", acct=acct, request_id=rid, signal=sid)); return rid, None

# ------------------------------------------------------------------ signal placement

NEWS_P = ROOT / "news_calendar.json"
def news_events():
    ev = [dict(title=t, t=dt.datetime.fromisoformat(x).timestamp(), src="static") for t, x in NEWS_STATIC]
    try: ev += json.loads(NEWS_P.read_text()).get("events", [])
    except Exception: pass
    return ev
def news_block(t=None):
    """-> the high-impact USD event whose +-NEWS_PAD window contains t, else None."""
    t = t or time.time()
    for e in news_events():
        if e["t"] - NEWS_PAD <= t <= e["t"] + NEWS_PAD: return e
    return None
def news_fetch():
    import urllib.request
    r = urllib.request.urlopen(urllib.request.Request(NEWS_URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=20)
    rows = json.loads(r.read().decode("utf-8", "replace"))
    keep = [dict(title=x.get("title"), t=dt.datetime.fromisoformat(x["date"]).timestamp(), impact=x.get("impact"), src="ff") for x in rows
            if x.get("country") == "USD" and (x.get("impact") == "High" or (x.get("impact") in ("High", "Medium") and NEWS_RX.search(x.get("title") or "")))]
    old = []
    try: old = [e for e in json.loads(NEWS_P.read_text()).get("events", []) if e.get("src") == "ff" and time.time() - e["t"] < 8 * 86400]
    except Exception: pass
    seen = set(); ev = []
    for e in sorted(old + keep, key=lambda e: e["t"]):
        k = (e["title"], int(e["t"]))
        if k not in seen: seen.add(k); ev.append(e)
    tmp = NEWS_P.with_suffix(".tmp"); tmp.write_text(json.dumps(dict(fetched=now_iso(), url=NEWS_URL, events=ev), indent=1)); os.replace(tmp, NEWS_P)
    return len(keep)
POS_SD = {0: 1, 1: -1}; ORD_SD = {2: 1, 3: -1, 4: 1, 5: -1, 6: 1, 7: -1}
def open_risk(acct, vp, sym, side, eq):
    """Summed SL risk ($) of this copier's own positions + pendings on sym in direction side. A ticket without SL counts as the whole cap."""
    sd = 1 if side == "BUY" else -1; b = bsym(acct, sym); tot = 0.0; n = 0
    for rows, m in ((vp["positions"], POS_SD), (vp["orders"], ORD_SD)):
        for r in rows:
            if r["sym"] != b or m.get(r["type"]) != sd: continue
            n += 1
            if r["sl"] <= 0: tot += EXPO_CAP_PCT * eq; continue
            tot += max(0.0, sd * (r["price"] - r["sl"])) * r["vol"] * XAU_CONTRACT
    return round(tot, 2), n
def calc_lot(acct, a, vp, sym, nlegs, side=None, ent=None, sl=None, ntp=None):
    """David 8 Dec 2026 14:55 SAST: lot per leg = floor(equity/LOT_PER_EQUITY)*0.01, clamp [LOT_MIN, LOT_MAX], round down to the broker volume step, capped by the EA's VP max lot,
    then scaled down (or fewer legs) so that nlegs*lot*margin_per_lot <= MARGIN_USE*free_margin. Equity unavailable -> last known value."""
    sp = a["spec"][sym]; info = dict(acct=acct, symbol=sym)
    eq = a.get("equity") or 0.0
    if eq > 0: ST.setdefault("last_eq", {})[acct] = eq
    else: eq = ST.get("last_eq", {}).get(acct, 0.0); info["equity_fallback"] = True
    step = sp.get("vstep") or 0.01; vmin = sp.get("vmin") or 0.01
    lot = LOTS[acct] if not AUTO_LOT else min(LOT_MAX, max(LOT_MIN, math.floor(eq / LOT_PER_EQUITY) * 0.01))
    info.update(equity=round(eq, 2), raw_lot=round(lot, 2))
    dist = abs(ent - sl) if (ent is not None and sl) else 0.0
    upg = sym == "XAUUSD" and dist > 0
    if RISK_LOT and upg:
        rl = min(LOT_MAX, max(LOT_MIN, math.floor(eq * RISK_PCT / (dist * XAU_CONTRACT * max(1, ntp or nlegs)) / step + 1e-9) * step))
        info.update(risk_lot=round(rl, 2), risk_pct=RISK_PCT, sl_dist=round(dist, 2), risk_legs=ntp or nlegs, legacy_lot=round(lot, 2))
        if not UPG_LOGONLY: lot = rl
    cap = min([x for x in (vp.get("maxlot"), sp.get("vmax"), LOT_MAX if AUTO_LOT else None, LOTCAP.get(acct) or None) if x])
    lot = min(lot, cap)
    lot = round(max(vmin, math.floor(lot / step + 1e-9) * step), 2)
    if EXPO_CAP and upg:
        cur, ntk = open_risk(acct, vp, sym, side, eq); allow = EXPO_CAP_PCT * eq - cur; per = dist * XAU_CONTRACT; need = nlegs * lot * per
        info.update(expo_open=cur, expo_tickets=ntk, expo_allow=round(allow, 2), expo_need=round(need, 2), expo_cap_pct=EXPO_CAP_PCT)
        if need > allow:
            l2 = math.floor(max(allow, 0) / (nlegs * per) / step + 1e-9) * step
            if l2 >= vmin - 1e-9: info["expo_lot"] = round(l2, 2); nl_e = nlegs
            else:
                nl_e = int(max(allow, 0) // (per * vmin)); l2 = vmin; info["expo_legs"] = nl_e
            if UPG_LOGONLY: info["expo_decision_shadow"] = "SKIP" if nl_e < 1 else "SHRINK"
            else:
                if nl_e < 1:
                    if not MIN_LOT_FLOOR: info["decision"] = "EXPOSURE_CAP"; return None, 0, info
                    fr = vmin * per; info.update(floor=True, floor_why="EXPOSURE_CAP", floor_risk_usd=round(fr, 2), floor_max_risk_pct=FLOOR_MAX_RISK_PCT)
                    if FLOOR_MAX_RISK_PCT > 0 and fr > FLOOR_MAX_RISK_PCT * eq:
                        info.update(floor_skipped=True, floor_skip_reason="FLOOR_RISK_%.2f_USD_EXCEEDS_%.0f%%_OF_EQUITY_%.2f" % (fr, FLOOR_MAX_RISK_PCT * 100, FLOOR_MAX_RISK_PCT * eq), decision="FLOOR_SKIPPED"); return None, 0, info
                    nl_e = 1; l2 = vmin
                lot = round(l2, 2); nlegs = nl_e
    mpl = vp.get("mpl", {}).get(bsym(acct, sym)); free = vp.get("free_margin")
    if mpl and free is not None:
        need = nlegs * lot * mpl; budget = free * MARGIN_USE
        info.update(margin_per_lot=mpl, free_margin=round(free, 2), margin_need=round(need, 2), margin_budget=round(budget, 2))
        if need > budget:
            l2 = math.floor(budget / (nlegs * mpl) / step + 1e-9) * step
            if l2 >= vmin - 1e-9: lot = round(l2, 2); info["scaled_lot"] = lot
            else:
                n2 = int(budget // (mpl * vmin)); info["scaled_legs"] = n2; lot = round(vmin, 2); nlegs = n2
                if n2 < 1: info["decision"] = "NO_MARGIN"; return None, 0, info
    info.update(lot=lot, legs=nlegs); return lot, nlegs, info
def same_signal(a, b): return a["symbol"] == b["symbol"] and a["side"] == b["side"] and abs(a["entry"] - b["entry"]) < 1e-6 and abs(a["sl"] - b["sl"]) < 1e-6
async def place_signal(src, msg_id, sig, t_post, dbl=False):
    sid = "%s:%s" % (src, msg_id)
    rec = dict(signal=sid, source=src, msg_id=msg_id, posted_utc=now_iso(t_post), **sig)
    if sig.get("error") or not sig.get("tps"): jlog("signals.jsonl", dict(rec, decision="SKIP_" + (sig.get("error") or "NO_VALID_TP"))); return
    if sig["symbol"] not in TSYM: jlog("signals.jsonl", dict(rec, decision="SKIP_SYMBOL_NOT_ON_ANY_TERMINAL")); return
    if src == "pat" and not PAT_PLACE: jlog("signals.jsonl", dict(rec, decision="LOG_ONLY_PAT_PLACEMENT_OFF")); return
    for osid, o in ST["signals"].items():
        if time.time() - o["t"] < DEDUP_SEC and fam(o["source"]) == fam(src) and same_signal(o["sig"], sig):   # same source only (FXTV <-> FXTradingVision count as one; PAT is separate)
            jlog("signals.jsonl", dict(rec, decision="SKIP_DUPLICATE_OF", dup_of=osid)); return
    if NEWS_ON:
        nb = news_block(t_post if time.time() - t_post < 600 else None)
        if nb:
            rec["news_block"] = dict(title=nb["title"], event_utc=now_iso(nb["t"]))
            if not UPG_LOGONLY: jlog("signals.jsonl", dict(rec, decision="SKIP_NEWS_WINDOW")); return
    dbl_from = None
    if fam(src) == "fxtv" and DBL_ENABLE:
        arm = dbl_state()
        if arm:
            if t_post - arm["t"] <= DBL_WINDOW_SEC:
                dbl = True; dbl_from = arm.get("sid")
                dbl_disarm("USED_BY_%s" % sid)
            else: dbl_disarm("EXPIRED_BEFORE_%s" % sid)
    if dbl: rec["double_lot"] = True; rec["double_from"] = dbl_from or "IN_SIGNAL"
    entry = dict(source=src, t=time.time(), sig=sig, accts={})
    ST["signals"][sid] = entry; save_state(ST)
    decisions = {}
    for acct in ACCOUNTS:
        try:
            if killed(acct): decisions[acct] = "SKIP_KILL_SWITCH"; continue
            if sig["symbol"] not in prof(acct)["syms"]: decisions[acct] = "SKIP_SYMBOL_NOT_ON_%s_TERMINAL" % KIND.get(acct, "IC"); continue
            login = crm_login(acct); a = read_acct(acct); vp = read_vp(acct)
            if PLACE_ORDERS and not vp["enabled"]: decisions[acct] = "SKIP_EA_VP_NOT_ENABLED"; continue
            sp = a["spec"].get(sig["symbol"])
            if not sp: decisions[acct] = "SKIP_NO_PRICE"; continue
            room = MAX_PER_ACCT - len(vp["orders"]) - len(vp["positions"])
            is_pat = (src == "pat"); tags = PAT_TAGS if is_pat else FXTV_TAGS; lmap = None
            if is_pat:
                bid0, ask0 = sp["bid"], sp["ask"]
                if (sig["side"] == "BUY" and bid0 >= sig["tps"][0]) or (sig["side"] == "SELL" and ask0 <= sig["tps"][0]): decisions[acct] = "SKIP_TP1_ALREADY_REACHED"; continue
                idx = pat_pick(len(sig["tps"]), room); tps = [sig["tps"][i] for i in idx]
                lmap = "ALL_%d" % len(sig["tps"]) if len(idx) == len(sig["tps"]) else "TP" + ",TP".join(str(i + 1) for i in idx) + "_of_%d_room_%d" % (len(sig["tps"]), room)
            else: tps = sig["tps"][:max(0, room)]
            if not tps: decisions[acct] = "SKIP_CAP_9_FULL"; continue
            plan = [(j, c) for j in range(len(tps)) for c in (1, 2)] if (dbl and not is_pat) else [(j, 1) for j in range(len(tps))]   # double lot: 2 orders per TP
            side = sig["side"]; e = sig["entry"]; sl = sig["sl"]; bid, ask = sp["bid"], sp["ask"]
            px = ask if side == "BUY" else bid
            zone_mkt = False
            if sig.get("zone"):   # zone entry (e.g. 3777.3780 = 3777-3780): market if price is inside the zone, else the zone edge nearer to price (limit or stop)
                zlo, zhi = sig["entry_lo"], sig["entry_hi"]
                if zlo - TOL[sig["symbol"]] <= px <= zhi + TOL[sig["symbol"]]: zone_mkt = True
                else: e = zlo if px < zlo else zhi
            if (side == "BUY" and bid <= sl) or (side == "SELL" and ask >= sl): decisions[acct] = "SKIP_PRICE_THROUGH_SL"; continue
            if sig.get("now") or zone_mkt or abs(px - e) <= TOL[sig["symbol"]]: otype, ent = "MARKET", px
            elif side == "BUY": otype, ent = ("LIMIT" if e < ask else "STOP"), e
            else: otype, ent = ("LIMIT" if e > bid else "STOP"), e
            lot, nl, linfo = calc_lot(acct, a, vp, sig["symbol"], len(plan), side=side, ent=ent, sl=sl, ntp=len(tps)); jlog("orders.jsonl", dict(kind="LOT_CALC", signal=sid, double_lot=bool(dbl and not is_pat), **linfo))
            if not lot: decisions[acct] = "SKIP_EXPOSURE_CAP" if linfo.get("decision") == "EXPOSURE_CAP" else ("SKIP_FLOOR_MAX_RISK" if linfo.get("decision") == "FLOOR_SKIPPED" else "SKIP_MARGIN"); continue
            plan = plan[:nl]
            if len(plan) > room:
                jlog("orders.jsonl", dict(kind="DBL_CAP", signal=sid, acct=acct, room=room, wanted=len(plan), placed=room)); plan = plan[:room]
            oexp = int(time.time()) + PEND_SEC
            legs = []
            for j, cp in plan:
                tp = tps[j]; extra = dict(copy=cp) if cp == 2 else {}
                if (side == "BUY" and tp <= ent) or (side == "SELL" and tp >= ent): legs.append(dict(tag=tags[j], skipped="TP_ALREADY_PASSED", **extra)); continue
                rid, ack = await send(acct, login, "OPEN", sig["symbol"], side, otype, ent, sl, tp, "0", oexp, tags[j], sid, lot=lot)
                legs.append(dict(tag=tags[j], tp=tp, request_id=rid, type=otype, status=(ack or {}).get("status", "TIMEOUT"),
                                 reason=(ack or {}).get("reason"), order=(ack or {}).get("order"), price=(ack or {}).get("price"), **extra))
            entry["accts"][acct] = dict(legs=legs, be_done=False, type=otype, entry=ent)
            if is_pat:
                placed = [l for l in legs if l.get("order") not in (None, "0")]
                if placed: entry["accts"][acct]["last_tag"] = placed[-1]["tag"]   # trailing applies to the LAST placed leg (highest TP)
                entry["accts"][acct]["map"] = lmap
            if dbl and not is_pat:
                entry["double_lot"] = True; entry["accts"][acct]["double_lot"] = True
                lmap = "DOUBLE_LOT_%d_orders_%d_TPs" % (sum(1 for l in legs if l.get("order") not in (None, "0")), len({l["tag"] for l in legs}))
            decisions[acct] = "PLACED_%s_%d_LEGS%s" % (otype, sum(1 for l in legs if l.get("status") in ("FILLED", "PLACED", "DRY")), (" [" + lmap + "]") if lmap else "")
        except Refuse as ex: decisions[acct] = "REFUSED_" + str(ex)
        except Exception as ex: decisions[acct] = "ERROR_" + type(ex).__name__ + ":" + str(ex)[:120]
    save_state(ST)
    jlog("signals.jsonl", dict(rec, decision=decisions))

# ------------------------------------------------------------------ follow-ups (copier's own tickets only)
def own_tickets(acct, sid, vp):
    """-> list of (leg, kind('pos'|'ord'), row) for this signal's legs that are still open on the account."""
    out = []; a = ST["signals"].get(sid, {}).get("accts", {}).get(acct)
    if not a: return out
    for l in a["legs"]:
        o = l.get("order")
        if not o or o == "0": continue
        for p in vp["positions"]:
            if p["ident"] == o or p["ticket"] == o: out.append((l, "pos", p))
        for r in vp["orders"]:
            if r["ticket"] == o: out.append((l, "ord", r))
    return out
def active_sids(src, max_age=5 * 86400):
    # follow-ups apply to the active signals of the SAME source family only (FXTV + FXTradingVision are one family; PAT is separate)
    return [s for s, o in sorted(ST["signals"].items(), key=lambda kv: kv[1]["t"]) if time.time() - o["t"] < max_age and fam(o["source"]) == fam(src)]
async def apply_followup(src, msg_id, f):
    sids = active_sids(src); res = {}
    if not sids: jlog("followups.jsonl", dict(source=src, msg_id=msg_id, followup=f, result="NO_ACTIVE_SIGNALS")); return
    for acct in ACCOUNTS:
        try:
            if killed(acct): res[acct] = "SKIP_KILL_SWITCH"; continue
            login = crm_login(acct); a = read_acct(acct); vp = read_vp(acct); acts = []
            targets = sids if f["kind"] in ("BE", "SL_TO", "CLOSE_ALL") else sids[-1:]
            for sid in targets:
                sig = ST["signals"][sid]["sig"]; sp = a["spec"].get(sig["symbol"])
                if not sp: continue
                buy = sig["side"] == "BUY"
                for l, kind, row in own_tickets(acct, sid, vp):
                    if f["kind"] == "BE" and kind == "pos":
                        op = row["price"]; ok = (sp["bid"] > op) if buy else (sp["ask"] < op)
                        if ok and abs(row["sl"] - op) > 1e-6:
                            _, ak = await send(acct, login, "SLTP", row["sym"], sl=op, tp=row["tp"], ticket=row["ticket"], tag=l["tag"], sid=sid); acts.append((sid, l["tag"], "BE", (ak or {}).get("status")))
                    elif f["kind"] == "SL_TO":
                        p = f["price"]
                        if abs(p - sig["entry"]) > 0.2 * sig["entry"]: continue
                        if kind == "pos":
                            ok = (sp["bid"] > p) if buy else (sp["ask"] < p)
                            act = "SLTP" if ok else "CLOSE"
                            _, ak = await send(acct, login, act, row["sym"], sl=p if ok else 0, tp=row["tp"], ticket=row["ticket"], tag=l["tag"], sid=sid)
                        else:
                            _, ak = await send(acct, login, "SLTP", row["sym"], sl=p, tp=row["tp"], ticket=row["ticket"], tag=l["tag"], sid=sid); act = "SLTP_PENDING"
                        acts.append((sid, l["tag"], act, (ak or {}).get("status")))
                    elif f["kind"] == "CLOSE_ALL" or (f["kind"] == "CLOSE_TP" and l["tag"] == "ABCDEFGH"[f["n"] - 1]):
                        act = "CLOSE" if kind == "pos" else "CANCEL"
                        _, ak = await send(acct, login, act, row["sym"], ticket=row["ticket"], tag=l["tag"], sid=sid); acts.append((sid, l["tag"], act, (ak or {}).get("status")))
                    elif f["kind"] == "CANCEL" and kind == "ord":
                        _, ak = await send(acct, login, "CANCEL", row["sym"], ticket=row["ticket"], tag=l["tag"], sid=sid); acts.append((sid, l["tag"], "CANCEL", (ak or {}).get("status")))
            res[acct] = acts or "NOTHING_TO_DO"
        except Refuse as ex: res[acct] = "REFUSED_" + str(ex)
        except Exception as ex: res[acct] = "ERROR_" + type(ex).__name__ + ":" + str(ex)[:120]
    jlog("followups.jsonl", dict(source=src, msg_id=msg_id, followup=f, result=res))

async def auto_be():
    """After a signal's TP1 leg (tag A) is gone while it had filled and price is on the profit side, move the sibling legs' SL to entry once."""
    for acct in ACCOUNTS:
        try:
            if killed(acct) or not PLACE_ORDERS: continue
            vp = read_vp(acct); a = read_acct(acct); login = None
            for sid, o in list(ST["signals"].items()):
                ac = o["accts"].get(acct)
                if not ac or ac.get("be_done") or ac.get("done") or time.time() - o["t"] > 5 * 86400: continue
                sig = o["sig"]; sp = a["spec"].get(sig["symbol"]); buy = sig["side"] == "BUY"
                if not sp: continue
                legA = next((l for l in ac["legs"] if l.get("tag") == "A" and l.get("order") not in (None, "0")), None)
                if not legA: continue
                live = own_tickets(acct, sid, vp)
                a_live = [x for x in live if x[0] is legA]
                if a_live:
                    if a_live[0][1] == "pos": legA["seen_pos"] = True
                    continue
                tp1 = sig["tps"][0]; hit = (max(sp["bid"], 0) >= tp1 - 1e-9) if buy else (sp["ask"] <= tp1 + 1e-9)
                profit_side = (sp["bid"] > ac["entry"]) if buy else (sp["ask"] < ac["entry"])
                rest = [x for x in live if x[1] == "pos"]
                if not rest: ac["be_done"] = True; continue
                if not profit_side: continue
                login = login or crm_login(acct)
                for l, kind, row in rest:
                    if abs(row["sl"] - row["price"]) > 1e-6:
                        _, ak = await send(acct, login, "SLTP", row["sym"], sl=row["price"], tp=row["tp"], ticket=row["ticket"], tag=l["tag"], sid=sid)
                        jlog("followups.jsonl", dict(source=o["source"], auto="BE_AFTER_TP1", signal=sid, acct=acct, tag=l["tag"], status=(ak or {}).get("status"), tp1_price_now=hit))
                ac["be_done"] = True
            save_state(ST)
        except Refuse: pass
        except Exception as ex: jlog("errors.jsonl", dict(where="auto_be", acct=acct, err=type(ex).__name__ + ":" + str(ex)[:200]))


async def auto_cancel():
    """David 8 Dec 2026 14:51 SAST: every VIP account - if a signal's pending legs are still unfilled and price reaches that signal's TP1
    (sell: bid <= TP1, buy: ask >= TP1), cancel ALL that signal's unfilled legs and mark the signal done for the account. Own-magic tickets only. Every cancel logged."""
    for acct in ACCOUNTS:
        try:
            if killed(acct) or not PLACE_ORDERS: continue
            vp = read_vp(acct); a = read_acct(acct); login = None; changed = False
            for sid, o in list(ST["signals"].items()):
                ac = o["accts"].get(acct); sig = o["sig"]
                if not ac or ac.get("pend_done") or ac.get("done") or time.time() - o["t"] > 5 * 86400: continue
                sp = a["spec"].get(sig["symbol"])
                if not sp: continue
                buy = sig["side"] == "BUY"; tp1 = sig["tps"][0]
                if not ((sp["ask"] >= tp1) if buy else (sp["bid"] <= tp1)): continue
                live = own_tickets(acct, sid, vp)
                pend = [x for x in live if x[1] == "ord"]
                if pend:
                    login = login or crm_login(acct)
                    for l, kind, row in pend:
                        _, ak = await send(acct, login, "CANCEL", row["sym"], ticket=row["ticket"], tag=l["tag"], sid=sid)
                        jlog("followups.jsonl", dict(source=o["source"], auto="CANCEL_AT_TP1", signal=sid, acct=acct, tag=l["tag"], ticket=row["ticket"], tp1=tp1,
                                                     bid=sp["bid"], ask=sp["ask"], status=(ak or {}).get("status"), reason=(ak or {}).get("reason")))
                ac["pend_done"] = True; ac["pend_done_t"] = now_iso()
                if not [x for x in live if x[1] == "pos"]: ac["done"] = True
                changed = True
            if changed: save_state(ST)
        except Refuse: pass
        except Exception as ex: jlog("errors.jsonl", dict(where="auto_cancel", acct=acct, err=type(ex).__name__ + ":" + str(ex)[:200]))


async def news_cancel():
    """NEWS_FILTER: inside a high-impact USD window cancel this copier's own UNFILLED pendings (never touches positions). Logged per ticket."""
    if not NEWS_ON: return
    nb = news_block()
    if not nb: return
    for acct in ACCOUNTS:
        try:
            if killed(acct) or not PLACE_ORDERS: continue
            vp = read_vp(acct); login = None
            for sid, o in list(ST["signals"].items()):
                ac = o["accts"].get(acct)
                if not ac or ac.get("done") or time.time() - o["t"] > 5 * 86400: continue
                for l, kind, row in own_tickets(acct, sid, vp):
                    if kind != "ord" or l.get("news_cxl"): continue
                    if UPG_LOGONLY:
                        l["news_cxl"] = "SHADOW"; jlog("followups.jsonl", dict(source=o["source"], auto="NEWS_CANCEL_SHADOW", signal=sid, acct=acct, tag=l["tag"], ticket=row["ticket"], event=nb["title"])); continue
                    login = login or crm_login(acct)
                    _, ak = await send(acct, login, "CANCEL", row["sym"], ticket=row["ticket"], tag=l["tag"], sid=sid); l["news_cxl"] = (ak or {}).get("status", "TIMEOUT")
                    jlog("followups.jsonl", dict(source=o["source"], auto="NEWS_CANCEL", signal=sid, acct=acct, tag=l["tag"], ticket=row["ticket"], event=nb["title"], event_utc=now_iso(nb["t"]), status=(ak or {}).get("status")))
            save_state(ST)
        except Refuse: pass
        except Exception as ex: jlog("errors.jsonl", dict(where="news_cancel", acct=acct, err=type(ex).__name__ + ":" + str(ex)[:200]))
NEWS_LAST = [0.0]
async def news_refresh():
    if not NEWS_ON or time.time() - NEWS_LAST[0] < NEWS_REFRESH: return
    NEWS_LAST[0] = time.time()
    try: n = await asyncio.to_thread(news_fetch); jlog("copier.log.jsonl", dict(event="NEWS_FETCH", usd_events=n))
    except Exception as ex: jlog("errors.jsonl", dict(where="news_fetch", err=type(ex).__name__ + ":" + str(ex)[:200]))

async def trail_all():
    """David 8 Dec 2026 15:19 SAST ("move the sl when tp2 hit not tp1"): NO SL move at TP1 (legs keep the posted SL). When TP2 is hit, the LAST leg's SL goes to entry (its open price)
    and then trails TRAIL_DIST behind price (favourable moves only, never tighter than the broker stop level, >= TRAIL_MIN_INT s between modifications per ticket, never backwards).
    Applies to already-open positions too. Own-magic tickets only (state file lists only VIP-magic rows). Channel follow-ups (BE / SL_TO / close / cancel) are handled by apply_followup().
    Disable with TRAIL_ENABLE=0."""
    if not TRAIL_ON: return
    for acct in ACCOUNTS:
        try:
            if killed(acct) or not PLACE_ORDERS: continue
            vp = read_vp(acct); a = read_acct(acct); login = None; changed = False
            for sid, o in list(ST["signals"].items()):
                ac = o["accts"].get(acct); sig = o["sig"]
                if not ac or ac.get("done") or time.time() - o["t"] > 5 * 86400 or sig["symbol"] not in TRAIL_SYMS or len(sig["tps"]) < 3: continue
                sp = a["spec"].get(sig["symbol"])
                if not sp: continue
                buy = sig["side"] == "BUY"; tps = sig["tps"]; ntp = len(tps)
                live = own_tickets(acct, sid, vp)
                pos = [x for x in live if x[1] == "pos"]
                if not pos: continue
                px = sp["bid"] if buy else sp["ask"]
                hw = ac.get("hw"); nh = px if hw is None else (max(hw, px) if buy else min(hw, px))
                if nh != hw: ac["hw"] = nh; changed = True
                if not ac.get("t2"):
                    if (nh >= tps[1]) if buy else (nh <= tps[1]):
                        ac["t2"] = True; ac["t2_t"] = now_iso(); changed = True
                        jlog("followups.jsonl", dict(source=o["source"], auto="TP2_HIT", signal=sid, acct=acct, hw=nh))
                    else: continue
                last_tag = ac.get("last_tag") or "ABCDEFGH"[ntp - 1]; point = sp.get("point") or 0.01; stopd = sp.get("stops", 0) * point + 2 * point
                lm = ac.setdefault("last_mod", {})
                for l, kind, row in pos:
                    if l["tag"] != last_tag: continue
                    t = (sp["bid"] - TRAIL_DIST) if buy else (sp["ask"] + TRAIL_DIST)
                    tgt = max(row["price"], t) if buy else min(row["price"], t)
                    tgt = round(tgt, sp["digits"])
                    fav = (tgt > row["sl"] + 1e-9) if buy else (row["sl"] <= 0 or tgt < row["sl"] - 1e-9)
                    if not fav: continue
                    if row["sl"] > 0 and abs(tgt - row["sl"]) < TRAIL_STEP and abs(tgt - row["price"]) > 1e-6: continue
                    if (buy and tgt > sp["bid"] - stopd) or (not buy and tgt < sp["ask"] + stopd): continue
                    if time.time() - lm.get(row["ticket"], 0) < TRAIL_MIN_INT: continue
                    login = login or crm_login(acct)
                    _, ak = await send(acct, login, "SLTP", row["sym"], sl=tgt, tp=row["tp"], ticket=row["ticket"], tag=l["tag"], sid=sid)
                    lm[row["ticket"]] = time.time(); changed = True
                    jlog("followups.jsonl", dict(source=o["source"], auto="TP2_BE_TRAIL", signal=sid, acct=acct, tag=l["tag"], ticket=row["ticket"], new_sl=tgt, old_sl=row["sl"], status=(ak or {}).get("status")))
            if changed: save_state(ST)
        except Refuse: pass
        except Exception as ex: jlog("errors.jsonl", dict(where="trail", acct=acct, err=type(ex).__name__ + ":" + str(ex)[:200]))

def by_source(acct, vp):
    """Per-source P/L (David 8 Dec 16:19): open P/L from the EA's own positions; realized_est = last seen floating P/L of a leg when its position disappeared (SL/TP/trail/close) - an ESTIMATE."""
    pos = {}
    for p in vp["positions"]: pos[p["ident"]] = p; pos[p["ticket"]] = p
    out = {}
    for sid, o in ST["signals"].items():
        ac = o["accts"].get(acct)
        if not ac: continue
        b = out.setdefault(fam(o["source"]), dict(open_pl=0.0, open_legs=0, pending_legs=0))
        for l in ac["legs"]:
            od = l.get("order")
            if od and od in pos and not l.get("booked"): b["open_pl"] = round(b["open_pl"] + pos[od]["profit"], 2); b["open_legs"] += 1
        b["pending_legs"] += len([1 for l in ac["legs"] if l.get("order") not in (None, "0") and not l.get("booked") and l.get("order") not in pos and l.get("order") in {r["ticket"] for r in vp["orders"]}])
    for f, b in ST.get("pnl", {}).get(acct, {}).items(): out.setdefault(f, dict(open_pl=0.0, open_legs=0, pending_legs=0)).update(b)
    return out

def pnl_track():
    changed = False
    for acct in ACCOUNTS:
        try: vp = read_vp(acct)
        except Exception: continue
        pos = {}
        for p in vp["positions"]: pos[p["ident"]] = p; pos[p["ticket"]] = p
        book = ST.setdefault("pnl", {}).setdefault(acct, {})
        for sid, o in ST["signals"].items():
            ac = o["accts"].get(acct)
            if not ac or time.time() - o["t"] > 6 * 86400: continue
            f = fam(o["source"]); b = book.setdefault(f, dict(realized_est=0.0, legs_closed=0, wins=0, losses=0))
            for l in ac["legs"]:
                od = l.get("order")
                if not od or od == "0" or l.get("booked"): continue
                p = pos.get(od)
                if p:
                    if not l.get("seen_pos"): l["seen_pos"] = True; changed = True
                    if l.get("last_pl") != p["profit"]: l["last_pl"] = p["profit"]; changed = True
                elif l.get("seen_pos") and "last_pl" in l:   # only legs whose floating P/L this tracker actually observed
                    pl = l["last_pl"]; b["realized_est"] = round(b["realized_est"] + pl, 2); b["legs_closed"] += 1; b["wins" if pl > 0 else "losses"] += 1
                    l["booked"] = True; changed = True
                    jlog("pnl.jsonl", dict(source=o["source"], family=f, signal=sid, acct=acct, tag=l["tag"], ticket=od, pl_est=pl, note="last seen floating P/L before the position disappeared"))
    if changed: save_state(ST)

def write_status(extra):
    s = dict(t=now_iso(), place_orders=PLACE_ORDERS, accounts={}, vp_magic=VP_MAGIC, max_per_acct=MAX_PER_ACCT, lots=LOTS, kinds=KIND, auto_lot=dict(on=AUTO_LOT, per_equity=LOT_PER_EQUITY, min=LOT_MIN, max=LOT_MAX, margin_use=MARGIN_USE), trail=dict(be_after_tp1=BE_AFTER_TP1, on=TRAIL_ON, dist=TRAIL_DIST, min_int=TRAIL_MIN_INT), source_cfg=dict(pat=dict(placing=PAT_PLACE, catchup_sec=PAT_CATCHUP_SEC), fxtv=dict(placing=True), double_lot=dict(enabled=DBL_ENABLE, window_sec=DBL_WINDOW_SEC, armed=bool(dbl_state()), armed_by=(dbl_state() or {}).get("sid"))),
             upgrades=dict(log_only=UPG_LOGONLY, risk_lot=dict(on=RISK_LOT, pct=RISK_PCT), exposure_cap=dict(on=EXPO_CAP, pct=EXPO_CAP_PCT), news=dict(on=NEWS_ON, pad_min=NEWS_PAD // 60,
                           blocked_now=(news_block() or {}).get("title") if NEWS_ON else None, next=next(({"title": e["title"], "utc": now_iso(e["t"])} for e in sorted(news_events(), key=lambda e: e["t"]) if e["t"] + NEWS_PAD > time.time()), None) if NEWS_ON else None)), **extra)
    for acct in ACCOUNTS:
        try:
            vp = read_vp(acct); a = read_acct(acct)
            try: nl = calc_lot(acct, a, vp, "XAUUSD", 3)[0]
            except Exception: nl = None
            s["accounts"][acct] = dict(auto_lot_now=nl, kind=KIND.get(acct, "IC"), lot=LOTS[acct], ea_version=vp["version"], enabled=vp["enabled"], killed_ea=vp["killed"], kill_file=killed(acct),
                                       orders=len(vp["orders"]), positions=len(vp["positions"]), equity=a["equity"],
                                       vip_open_pl=round(sum(p["profit"] for p in vp["positions"]), 2), by_source=by_source(acct, vp),
                                       exposure=dict(buy=open_risk(acct, vp, "XAUUSD", "BUY", a["equity"])[0], sell=open_risk(acct, vp, "XAUUSD", "SELL", a["equity"])[0], cap=round(EXPO_CAP_PCT * a["equity"], 2)))
        except Exception as ex: s["accounts"][acct] = dict(error=str(ex)[:120], kill_file=killed(acct))
    try:   # SMC bot (abutron-smc-bot.service) status, merged read-only
        s["smc"] = json.loads((ROOT / "smc_status.json").read_text())
    except Exception as ex: s["smc"] = dict(error="no smc_status.json: " + type(ex).__name__)
    s["min_lot_floor"] = MIN_LOT_FLOOR
    tmp = ROOT / "status.tmp"; tmp.write_text(json.dumps(s, indent=1)); os.replace(tmp, ROOT / "status.json")

async def housekeeping(meta):
    while True:
        for acct in ACCOUNTS:
            try: sync_flags(acct)
            except Exception as ex: jlog("errors.jsonl", dict(where="flags", acct=acct, err=str(ex)[:200]))
        await auto_cancel()
        await news_refresh(); await news_cancel()
        if BE_AFTER_TP1: await auto_be()
        await trail_all()
        try: pnl_track()
        except Exception as ex: jlog("errors.jsonl", dict(where="pnl_track", err=type(ex).__name__ + ":" + str(ex)[:200]))
        try: write_status(meta)
        except Exception as ex: jlog("errors.jsonl", dict(where="status", err=str(ex)[:200]))
        for p in [p for acct in ACCOUNTS for p in files(acct).glob("ABXVP_ORDER_ACK_V1_*.txt") if time.time() - p.stat().st_mtime > 3 * 86400]:
            try: p.unlink()
            except Exception: pass
        await asyncio.sleep(3)

def dbl_state():
    a = ST.get("dbl_arm", {}).get("fxtv")
    return a if a and a.get("armed") else None
def dbl_disarm(why):
    a = ST.setdefault("dbl_arm", {}).get("fxtv")
    if a and a.get("armed"):
        a["armed"] = False; a["disarmed"] = why; a["disarmed_t"] = now_iso(); save_state(ST)
        jlog("followups.jsonl", dict(source=a.get("source"), msg_id=a.get("msg_id"), followup=dict(kind="DOUBLE_LOT"), result="DISARMED_" + why))

async def handle_text(src, mid, text, tpost, edited=False):
    if src == "pat":
        if PAT_PLACE:
            ST.setdefault("pat_seen", [])
            if mid in ST["pat_seen"]: return
            ST["pat_seen"] = (ST["pat_seen"] + [mid])[-300:]; save_state(ST)
        sig = parse_pat_signal(text)
        if sig:
            if sig.get("error"): jlog("signals.jsonl", dict(signal="pat:%s" % mid, source=src, msg_id=mid, posted_utc=now_iso(tpost), decision="SKIP_" + sig["error"], symbol=sig.get("symbol"), side=sig.get("side")))
            else: await place_signal(src, mid, sig, tpost)
            return
        for f in parse_pat_followup(text) or []:
            if f["kind"] == "CLOSE_ALL" and PAT_PLACE: await apply_followup(src, mid, f)
            else: jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=f, result="LOGGED_ONLY"))
        return
    sig = parse_signal(text)
    dl = parse_double_lot(text) if (fam(src) == "fxtv" and DBL_ENABLE) else None
    if sig:
        if edited:   # an edited signal is never placed again
            jlog("signals.jsonl", dict(signal="%s:%s" % (src, mid), source=src, msg_id=mid, decision="EDIT_IGNORED_SIGNAL")); return
        await place_signal(src, mid, sig, tpost, dbl=(dl == "SELF")); return
    if dl == "ARM":
        sid = "%s:%s" % (src, mid); d = ST.setdefault("dbl_arm", {}).setdefault("fxtv", {})
        if sid in d.get("seen", []): return   # same post seen again (mirror handled separately by text+time, or restart)
        dup = d.get("armed") and d.get("text") == " ".join(text.split()).lower() and abs(tpost - d.get("t", 0)) <= 600
        d["seen"] = (d.get("seen", []) + [sid])[-100:]
        if dup:
            save_state(ST); jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=dict(kind="DOUBLE_LOT"), result="MIRROR_DUPLICATE_OF_%s" % d.get("sid"))); return
        d.update(armed=True, t=tpost, sid=sid, source=src, msg_id=mid, text=" ".join(text.split()).lower(), armed_t=now_iso())
        save_state(ST); jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=dict(kind="DOUBLE_LOT"), result="ARMED_NEXT_NEW_TRADE_IDEA_WITHIN_%ds" % DBL_WINDOW_SEC, edited=edited)); return
    for f in parse_followup(text) or []:
        if f["kind"] in ("BE", "SL_TO", "CLOSE_ALL", "CLOSE_TP", "CANCEL"): await apply_followup(src, mid, f)
        else: jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=f, result="LOGGED_ONLY"))

async def main():
    from telethon import TelegramClient, events
    c = TelegramClient("/opt/abutron-tg/david", int(os.environ["TELEGRAM_API_ID"]), os.environ["TELEGRAM_API_HASH"])
    await c.connect()
    if not await c.is_user_authorized(): raise SystemExit("TELEGRAM_SESSION_NOT_AUTHORIZED")
    chats = {}
    async for d in c.iter_dialogs():
        for k, fn in SOURCES.items():
            if k not in chats and fn(d.name or ""): chats[k] = d.entity
    ids = {(await c.get_peer_id(e)): k for k, e in chats.items()}
    meta = dict(sources=sorted(chats), started=now_iso())
    jlog("copier.log.jsonl", dict(event="START", sources=sorted(chats), place_orders=PLACE_ORDERS, accounts=ACCOUNTS))
    lock = asyncio.Lock()
    @c.on(events.NewMessage(chats=list(chats.values())))
    async def on_msg(ev):
        src = ids.get(ev.chat_id, "unknown"); text = ev.raw_text or ""; tpost = ev.message.date.timestamp()
        jlog("messages.jsonl", dict(source=src, msg_id=ev.id, posted_utc=now_iso(tpost), text=text, media=type(ev.message.media).__name__ if ev.message.media else None))
        async with lock:
            await handle_text(src, ev.id, text, tpost)
    @c.on(events.MessageEdited(chats=list(chats.values())))
    async def on_edit(ev):   # only used for "double lot" (a signal posted first and edited to add DOUBLE LOTSIZE); signals are never re-placed
        src = ids.get(ev.chat_id, "unknown"); text = ev.raw_text or ""
        if fam(src) != "fxtv" or not DBL_ENABLE: return
        jlog("messages.jsonl", dict(source=src, msg_id=ev.id, posted_utc=now_iso(ev.message.date.timestamp()), text=text, edit=True))
        async with lock:
            await handle_text(src, ev.id, text, time.time(), edited=True)
    asyncio.get_event_loop().create_task(housekeeping(meta))
    if PAT_CATCHUP_SEC > 0 and "pat" in chats:   # read-only: replay still-fresh PAT posts that arrived while the copier did not listen to PAT
        try:
            msgs = [m for m in await c.get_messages(chats["pat"], limit=25) if m.date and time.time() - m.date.timestamp() <= PAT_CATCHUP_SEC]
            for m in sorted(msgs, key=lambda x: x.id):
                async with lock: await handle_text("pat", m.id, m.raw_text or "", m.date.timestamp())
            jlog("copier.log.jsonl", dict(event="PAT_CATCHUP", considered=len(msgs), window_sec=PAT_CATCHUP_SEC))
        except Exception as ex: jlog("errors.jsonl", dict(where="pat_catchup", err=type(ex).__name__ + ":" + str(ex)[:200]))
    await c.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())
