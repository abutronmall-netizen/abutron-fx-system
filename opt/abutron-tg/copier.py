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
from tgparse import parse_signal, parse_followup, parse_pat_signal, parse_pat_followup, parse_double_lot, parse_eddi_signal, parse_now_headsup, parse_uk_signal, parse_uk_followup, parse_rex_signal, parse_rex_cancel, parse_chartanalysis_signal, parse_puprime_signal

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
        "FP": dict(broker="FP Markets", server="FPMarketsSC-Demo", syms={"XAUUSD"}, bmap={"XAUUSD": "XAUUSD.r"}),
        # AF-127 (David Walker 9 Dec 2026 03:21 SAST "Let it run on ultima markets"): Ultima Markets LIVE via AbutronUltimaVipCopierV1 (speaks canonical XAUUSD).
        # Server comes from the CRM row (one of servers); trading also needs the cid in the root-owned allow file below.
        "UM": dict(broker="Ultima Markets", server="", servers={"UltimaMarkets-Live", "UltimaMarkets-Live 1", "UltimaMarkets-Live 2"}, syms={"XAUUSD"}, bmap={}, env="LIVE"),
        # David Walker 10 Dec 2026 22:32 SAST ("Yes, set up JustMarkets 3304 for bot trading"): JustMarkets LIVE (cent account, USC) via AbutronJustMarketsTraderV1
        # (same ABXVP_* protocol, speaks canonical XAUUSD, trades XAUUSD.c). Needs the cid in its own root-owned allow file + portal switch desired AND effective.
        "JM": dict(broker="JustMarkets", server="", servers={"JustMarkets-LIVE7"}, syms={"XAUUSD"}, bmap={}, env="LIVE", allow=Path("/etc/abutron/justmarkets-live-trading.allow"))}
LIVE_ALLOW = Path("/etc/abutron/ultima-live-trading.allow")
ULTIMA_STATUS = Path("/var/lib/abutron-ultima-status/status.json")
CRM_SRV = {}
def live_allowed(cid, allow=None):
    try: return cid in {x.strip() for x in (allow or LIVE_ALLOW).read_text().splitlines() if x.strip() and not x.startswith("#")}
    except OSError: return False
SW_LOGGED = {}
UM_ALERT_LAST = {}
def um_switch(cid, need_eff=True):
    """David Walker 9 Dec 2026 (pt443u "that switch must control the bot"): the portal 'Automatic trading' switch of the Ultima LIVE account.
    -> (True, "") only when apex_trade_controls has desired_enabled=1 AND effective_enabled=1. Anything else (OFF, row missing, DB unreadable) = OFF (fail safe)."""
    why = "PORTAL_SWITCH_UNREADABLE"
    try:
        db = sqlite3.connect("file:%s?mode=ro" % CRM_DB, uri=True, timeout=3)
        try:
            db.execute("PRAGMA query_only=ON")
            r = db.execute("SELECT desired_enabled,effective_enabled FROM apex_trade_controls WHERE connection_id=?", (cid,)).fetchone()
        finally: db.close()
        if r is None: why = "PORTAL_SWITCH_ROW_MISSING"
        elif r[0] == 1 and (r[1] == 1 or not need_eff): return True, ""
        else: why = "PORTAL_SWITCH_OFF"
    except Exception as ex:
        k = type(ex).__name__ + ":" + str(ex)[:120]
        if time.time() - SW_LOGGED.get(k, 0) > 60:
            SW_LOGGED[k] = time.time()
            try: jlog("errors.jsonl", dict(where="um_switch", err=k, treated_as="OFF"))
            except Exception: pass
    return False, why
def acct_switch(acct):
    """pt444u (David Walker 9 Dec 2026 "for all broker accounts"): every copier/SMC account obeys its own portal switch, fail safe OFF.
    Ultima: desired AND effective (portal-owned). Others: desired_enabled=1 (effective is owned by the legacy native readiness confirmers)."""
    return um_switch(CIDS.get(acct, ""), need_eff=(KIND.get(acct) in ("UM", "JM")))
def prof(acct): return PROF[KIND.get(acct, "IC")]
def srv(acct):
    P = prof(acct)
    if "servers" not in P: return P["server"]
    if acct not in CRM_SRV:
        try: crm_login(acct)
        except Exception: pass
    return CRM_SRV.get(acct, "")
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
# David 9 Dec 2026 01:22 SAST: @eddigoldtrader ("FOREX MIND MASTER", formerly goldtrade_zonefx) = source "eddi", own family "eddi". Matched by USERNAME (not title: the title is Unicode bold and was renamed).
# EDDI_PLACE=0 -> parse + log only; 1 -> trade on the demo accounts like FXTV (same risk lot 3%, shared 3% cap, two-leg floor, news filter), never double lot.
EDDI_PLACE = os.environ.get("EDDI_PLACE", "0") == "1"; EDDI_USERNAMES = {"eddigoldtrader"}
# David 11 Dec 2026 04:53 SAST (pt626u "run it together"): eddi premium/discount zone filter (study /root/eddi-ros-study). SELL only above / BUY only below the midpoint
# of the last 24 closed H1 bars' high/low range; unreadable bars -> skip (fail safe). Eddi only. TG_EDDI_ZONE_FILTER=0 turns it off (restart abutron-tg-copier.service).
import eddi_zone as EZ
EDDI_ZONE_FILTER = os.environ.get("TG_EDDI_ZONE_FILTER", "0") == "1"
# David 11 Dec 2026 05:21 SAST (pt627u "Yes but @ 5% auto-lot size per account equity for eddi too"): eddi-only 5 % auto-lot (Research OS rules) in eddi_sizing.py.
# TG_EDDI_5PCT=0 -> back to the V2 sizer for eddi too (restart abutron-tg-copier.service). Other sources are never affected.
import eddi_sizing as ES5
EDDI_5PCT = os.environ.get("TG_EDDI_5PCT", "0") == "1"
# David 11 Dec 2026 05:31 SAST (pt629u): equity step LADDER for eddi (band lot PER LEG x band legs, see /opt/abutron-lot-ladder/lot_ladder.py). TG_EDDI_LADDER=0 -> back to the 5 % sizer. Restart abutron-tg-copier.service after a change.
EDDI_LADDER = os.environ.get("TG_EDDI_LADDER", "0") == "1"
# David Walker 11 Dec 2026 18:07 SAST: Rex (@REXTradingSignall = "rex") and FXTV VIP 3.0 ("fxtv_vip3") use the SAME equity ladder as eddi (full band lot per leg, legs by equity). TG_LADDER_EXTRA_SOURCES=rex,fxtv_vip3. Unset = eddi only.
LADDER_SRCS = {"eddi"} | {x.strip() for x in os.environ.get("TG_LADDER_EXTRA_SOURCES", "").split(",") if x.strip()}
EDDI_RISK_PCT = float(os.environ.get("TG_EDDI_RISK_PCT", "0.05")); EDDI_OPEN_CAP_PCT = float(os.environ.get("TG_EDDI_OPEN_CAP_PCT", "0.15"))
EDDI_BLOCK_PCT = float(os.environ.get("TG_EDDI_BLOCK_OPEN_TRADE_PCT", "0.20")); EDDI_FLOOR_MARGIN_FRAC = float(os.environ.get("TG_EDDI_FLOOR_MARGIN_FRAC", "0.50"))
EDDI_FLOOR_MAX_PCT = float(os.environ.get("TG_EDDI_FLOOR_MAX_RISK_PCT", "1.00"))
# David Walker 9 Dec 2026 13:02 SAST (pt489u "ADD UNITED KINGS TO THE OTHER GROUPS"): @unitedkings1 ("United Kings | Gold & Forex Signals") = source "unitedkings", own family. Matched by exact USERNAME only (never the look-alikes unitedkings1_1 / unitedkings121).
# UK_PLACE=0 -> parse + log only; 1 -> trade on all copier accounts like eddi (same risk lot, caps, floor, news filter, 15% Ultima cap, never double lot). Its follow-up posts (CLOSE our trade now / breakeven / heads-up) are LOGGED ONLY, never applied.
UK_PLACE = os.environ.get("UK_PLACE", "0") == "1"; UK_USERNAMES = {"unitedkings1"}
# David Walker 9 Dec 2026 16:54 SAST ("THIS IS THE MAIN SIGNAL FROM NOW") + 16:56 SAST ("JUST THE SIGNALS"): "REX Trading Signal" @REXTradingSignall,
# channel id 3910633036 = source "rex", own family. Matched by exact channel id or exact username only (never the look-alikes REXTradingSignal / REXTradingSignalr).
# Only REX "Trade Setup #N" posts are placed; a "cancel" / "no longer valid" REPLY to a setup cancels that setup's pending orders; everything else is ignored.
REX_PLACE = os.environ.get("REX_PLACE", "0") == "1"; REX_CHANNEL_IDS = {3910633036}; REX_USERNAMES = {"rextradingsignall"}
# David approved 10 Dec 2026 20:23 SAST: add "XAUUSD CHART ANALYSIS" @XAUUSD_CHART51 (channel id 2184021190) = source "chartanalysis" and
# "Puprime Fx gold Trading" @sameerfxvip (channel id 3440771934) = source "puprime", each its own family. Matched by exact channel id (or exact username).
# Full zone signals only (posted SL/TP); their heads-ups ("GOLD SELL NOW 3773", "New entry sell 3786") are ignored -> no NOW entry. Follow-ups logged only.
# DEMO_ONLY_SOURCES: these two sources may reach ONLY the IC DEMO accounts 9839 and 9310 (never ULTIMA or any other/live account), enforced in code.
CA_PLACE = os.environ.get("CA_PLACE", "0") == "1"; CA_CHANNEL_IDS = {2184021190}; CA_USERNAMES = {"xauusd_chart51"}
PP_PLACE = os.environ.get("PP_PLACE", "0") == "1"; PP_CHANNEL_IDS = {3440771934}; PP_USERNAMES = {"sameerfxvip"}
DEMO_ONLY_SOURCES = {"chartanalysis": {"9839", "9310"}, "puprime": {"9839", "9310"}}
def reply_id(m):
    rt = getattr(m, "reply_to", None)
    return getattr(rt, "reply_to_msg_id", None) if rt is not None else None
# Per-account source allow-list: ACCT_<ACCT>_SOURCES=a,b restricts NEW signals / NOW entries of that account to those sources. Empty = all sources (unchanged).
def acct_source_ok(acct, src):
    only = DEMO_ONLY_SOURCES.get(src)
    if only is not None and acct not in only: return False   # ADD2: chartanalysis / puprime -> IC DEMO 9839 + 9310 only
    allow = [x.strip() for x in os.environ.get("ACCT_%s_SOURCES" % acct, "").split(",") if x.strip()]
    return (not allow) or (src in allow)
FAMILY = {"fxtv_vip3": "fxtv", "fxtradingvision": "fxtv", "pat": "pat", "eddi": "eddi", "unitedkings": "unitedkings", "rex": "rex"}   # dedupe + channel follow-ups are scoped to the same family (source)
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
# David Walker 9 Dec 2026 (pt464u): ULTIMA floor max-risk cap for ALL signals (normal full signals and NOW entries), USD vs equity, no EUR conversion. 0 = use FLOOR_MAX_RISK_PCT. Other accounts keep FLOOR_MAX_RISK_PCT.
FLOOR_MAX_RISK_PCT_ULTIMA = float(os.environ.get("FLOOR_MAX_RISK_PCT_ULTIMA", "0") or 0)
# David 9 Dec 2026 00:32 SAST: MIN_LOT_FLOOR_LEGS=2 -> the floor places TWO 0.01 legs (TP1 + last TP) when the 10% cap fits both (cap applied per leg, cumulative) and the signal has >=2 TPs; else one leg.
FLOOR_LEGS = 2 if os.environ.get("MIN_LOT_FLOOR_LEGS", "1") == "2" else 1
# ---- SIZER V2 (David Walker 10 Dec 2026 23:30 SAST pt587u "MAKE IT AUTO- LOT SIZE PER ACCOUNT EQUITY"). Root cause of the 8 Dec 0.03-0.10 lot legs:
# AUTO_LOT sized every leg as floor(equity/LOT_PER_EQUITY)*0.01 (LOT_PER_EQUITY=100 -> 0.10 on IC 9839 ~$1,063, 0.03 on 9310 ~$360; later 200 -> 0.05) with NO stop-loss
# distance and NO risk cap (RISK_LOT/EXPOSURE_CAP only came at 16:46 UTC and only for XAUUSD with an SL). V2 replaces calc_lot for EVERY symbol/account:
#   lot/leg = equity * risk% / (legs * |entry-SL| * money-per-1.00-lot-per-1.00-price) using the BROKER's own tick value/size (TICK row / SPEC tick_value_loss/tick_size;
#   Ultima EUR without a TICK row: contract * USD->EUR from the IC EURUSD quote, 1:1 fallback = overstates risk), rounded DOWN to the broker step, then hard caps:
#   (1) SIG_MAX_RISK_PCT[_<ACCT>]: total risk of ALL legs of one signal (incl. min-lot floor and double lot) <= pct * equity;
#   (2) leg max lot = floor(equity * LEG_CAP_RISK_PCT / (max(SL, LEG_CAP_REF_MOVE_<SYM>) * money-per-lot)) (>= broker min, <= EA/broker max, LOT_MAX, SRC_LEG_MAX_LOT_<src>);
#   (3) ACCT_MAX_OPEN_RISK_PCT[_<ACCT>]: SL risk of this copier's own open positions+pendings (both sides; no-SL ticket = signal cap) + new <= pct * equity.
#   No live equity / no SL / no tick value -> SKIP. Even the min lot breaching a cap -> SKIP with the reason in LOT_CALC + signals.jsonl. SIZER_V2=0 = previous calc_lot.
SIZER_V2 = os.environ.get("SIZER_V2", "1") == "1"
def _envf(name, acct=None, default=0.0):
    v = (os.environ.get("%s_%s" % (name, acct)) if acct else None) or os.environ.get(name)
    try: return float(v) if v not in (None, "") else default
    except ValueError: return default
def sig_cap_pct(acct): return _envf("SIG_MAX_RISK_PCT", acct, 0.10)
def acct_cap_pct(acct): return _envf("ACCT_MAX_OPEN_RISK_PCT", acct, 0.15)
LEG_CAP_RISK_PCT = float(os.environ.get("LEG_CAP_RISK_PCT", "0.02"))
def leg_ref_move(sym): return _envf("LEG_CAP_REF_MOVE_" + sym, None, 0.0)
def src_risk_pct(acct, src): return _envf("SRC_RISK_PCT_%s" % src, None, 0.0) or _envf("RISK_PCT", acct, 0.02)
def src_leg_max(src): return _envf("SRC_LEG_MAX_LOT_%s" % src, None, 0.0)
# Dropped channels (David pt587u "Drop fxtradingvision"): still read (their follow-ups keep managing already-open legs) but never open new trades / NOW entries / arm double lot.
SRC_LOG_ONLY = {x.strip() for x in os.environ.get("SRC_LOG_ONLY", "").split(",") if x.strip()}
# Cross-channel DUPLICATE filter (pt587u "NO DUPLICATE SIGNALS"): a new signal / NOW entry with the same symbol + side and an entry within XDUP_TOL_<SYM> of a signal or NOW
# entry (ANY channel, including the same one) that already placed legs on THIS account within XDUP_WINDOW_SEC is skipped on this account (one trade per account), logged
# in dedup.jsonl + signals.jsonl. Zones count as overlapping when their [lo,hi] ranges (widened by the tolerance) intersect. XDUP_ENABLE=0 = off.
XDUP_ON = os.environ.get("XDUP_ENABLE", "1") == "1"; XDUP_WINDOW_SEC = int(os.environ.get("XDUP_WINDOW_SEC", "1800"))
def xdup_tol(sym): return _envf("XDUP_TOL_" + sym, None, 0.0) or 6 * TOL.get(sym, 0.0)
def _rng(sig):
    lo = sig.get("entry_lo"); hi = sig.get("entry_hi") or lo; e = sig.get("entry")
    if lo is None or hi is None: return (e, e)
    return (min(lo, hi), max(lo, hi))
def _placed_on(ac):
    return bool(ac) and any(l.get("order") not in (None, "0") or l.get("status") in ("FILLED", "PLACED", "DRY") for l in ac.get("legs", []))
def xdup_find(acct, my_id, sig, skip_ids=()):
    """-> id of an earlier signal/NOW entry that already traded this account with the same symbol+side and a similar entry, else None."""
    if not XDUP_ON: return None
    sym = sig["symbol"]; tol = xdup_tol(sym); lo, hi = _rng(sig)
    if lo is None: return None
    for k, o in list(ST.get("signals", {}).items()):
        if k == my_id or k in skip_ids or time.time() - o.get("t", 0) > XDUP_WINDOW_SEC: continue
        s2 = o.get("sig", {})
        if s2.get("symbol") != sym or s2.get("side") != sig["side"] or not _placed_on(o.get("accts", {}).get(acct)): continue
        l2, h2 = _rng(s2)
        if l2 is not None and lo - tol <= h2 and l2 <= hi + tol: return k
    for k, o in list(ST.get("now", {}).items()):
        if k == my_id or k in skip_ids or time.time() - o.get("t", 0) > XDUP_WINDOW_SEC: continue
        if o.get("symbol") != sym or o.get("side") != sig["side"]: continue
        ac = o.get("accts", {}).get(acct)
        if not _placed_on(ac): continue
        e2 = ac.get("entry") or o.get("ref") or o.get("now_price")
        if e2 is not None and lo - tol <= e2 <= hi + tol: return k
    return None
def xdup_log(acct, my_id, src, sig, dup_of):
    jlog("dedup.jsonl", dict(event="CROSS_CHANNEL_DUPLICATE_DROPPED", acct=acct, signal=my_id, source=src, symbol=sig.get("symbol"), side=sig.get("side"),
                             entry=sig.get("entry"), entry_lo=sig.get("entry_lo"), entry_hi=sig.get("entry_hi"), dup_of=dup_of, window_sec=XDUP_WINDOW_SEC, tol=xdup_tol(sig["symbol"])))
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
    P = prof(acct); env = P.get("env", "DEMO")
    if row[0] != P["broker"] or row[1] != env or (row[2] not in P["servers"] if "servers" in P else row[2] != P["server"]): raise Refuse("CRM_NOT_%s_%s" % (KIND.get(acct, "IC"), env))
    if env != "DEMO" and not live_allowed(cid, P.get("allow")): raise Refuse("LIVE_NOT_ALLOWLISTED")
    if "servers" in P: CRM_SRV[acct] = row[2]
    if row[3] != "CONNECTED" or not row[5] or row[6] != "approved": raise Refuse("CRM_NOT_CONNECTED")
    if True:   # pt443u/pt444u: the portal switch gates EVERY action on EVERY account (new orders, follow-ups, trailing, cancels)
        on, why = acct_switch(acct)
        if not on: raise Refuse(why)
    return str(row[4])
def read_acct(acct):
    if KIND.get(acct, "IC") in ("FP", "UM", "JM"):
        rows = lines(files(acct) / "ABXVP_STATE_V1.txt", "ABXVP_STATE_V1", CIDS[acct], 30)
        kv = {r[0]: r[1] for r in rows if len(r) == 2}
        if kv.get("GUARD") != "OK": raise Refuse("EA_GUARD_" + str(kv.get("GUARD")))
        env = prof(acct).get("env", "DEMO")
        if kv.get("SERVER") != srv(acct) or kv.get("TRADE_MODE") != env: raise Refuse("ACCOUNT_NOT_%s_%s" % (KIND.get(acct, "IC"), env))
        if env != "DEMO" and (kv.get("TERM_TRADE_ALLOWED") != "1" or kv.get("ACCT_TRADE_EXPERT") != "1"): raise Refuse("ALGO_TRADING_OFF")
        spec = {}
        for r in rows:
            if r[0] == "SPEC" and len(r) == 13 and float(r[3]) > 0:
                k = r[1].split(".")[0]; spec[k] = dict(bid=float(r[3]), ask=float(r[4]), digits=int(r[2]), stops=int(r[6]), point=float(r[12]), vmin=float(r[8]), vstep=float(r[9]), vmax=float(r[10]), contract=float(r[5]))
        # Cent accounts only (currency from the EA, e.g. USC): money per 1.00 lot per 1.00 price move in ACCOUNT currency = tick_value / tick_size
        # (TICK row of the JM EA). Used instead of XAU_CONTRACT=100 so risk caps compare with the cent equity as-is. Non-cent accounts: unchanged.
        cur = (kv.get("CURRENCY") or "").upper(); CENT_ACCT[acct] = cur in ("USC", "EUC", "GBC") or "CENT" in cur
        for r in rows:
            if CENT_ACCT[acct] and r[0] == "TICK" and len(r) >= 4 and float(r[2]) > 0 and float(r[3]) > 0: CVAL[acct] = float(r[3]) / float(r[2])
            if r[0] == "TICK" and len(r) >= 4 and float(r[2]) > 0 and float(r[3]) > 0 and r[1].split(".")[0] in spec: spec[r[1].split(".")[0]]["mpu"] = float(r[3]) / float(r[2])   # SIZER V2: broker tick value in account ccy
        return dict(equity=float(kv["EQUITY"]), balance=float(kv["BALANCE"]), spec=spec, currency=cur)
    rows = lines(files(acct) / "ABXIC_TRADE_ACCOUNT_V1.txt", "ABXIC_TRADE_ACCOUNT_V1", CIDS[acct], 30)
    kv = {r[0]: r[1] for r in rows if len(r) == 2}
    if kv.get("GUARD") != "OK": raise Refuse("EA_GUARD_" + str(kv.get("GUARD")))
    if kv.get("SERVER") != prof(acct)["server"] or kv.get("TRADE_MODE") != "DEMO": raise Refuse("ACCOUNT_NOT_IC_DEMO")
    spec = {r[1]: dict(bid=float(r[12]), ask=float(r[13]), digits=int(r[2]), stops=int(r[10]), point=float(r[3]), vmin=float(r[7]), vmax=float(r[8]), vstep=float(r[9]),
                       tsz=float(r[4]), tvl=float(r[5]), contract=float(r[15])) for r in rows if r[0] == "SPEC" and len(r) == 18 and float(r[12]) > 0}
    return dict(equity=float(kv["EQUITY"]), balance=float(kv["BALANCE"]), spec=spec, currency=(kv.get("CURRENCY") or "USD").upper())
CVAL = {}; CENT_ACCT = {}
def cval(acct): return CVAL.get(acct, XAU_CONTRACT) if CENT_ACCT.get(acct) else XAU_CONTRACT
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
    k = killed(acct) or not PLACE_ORDERS; sw_off = False
    if not k:   # pt444u: every account follows its portal switch (OFF: ENABLE removed + KILL flag = EA cancels own pendings; unreadable: ENABLE removed only)
        on, why = acct_switch(acct)
        if not on: k = True; sw_off = (why == "PORTAL_SWITCH_OFF")
    if not k and prof(acct).get("env", "DEMO") != "DEMO":   # LIVE: EA stays disabled until the CRM row is CONNECTED + allow-listed (+ Ultima: portal switch ON)
        try: crm_login(acct)
        except Refuse as ex: k = True; sw_off = sw_off or (str(ex) == "PORTAL_SWITCH_OFF")
        except Exception: k = True
    # Ultima switch OFF: remove ENABLE and raise the KILL flag (EA then cancels only its own VIP pendings and rejects requests; open positions are never touched)
    put_flag(acct, "ABXVP_KILL_V1.txt", killed(acct) or sw_off); put_flag(acct, "ABXVP_ENABLE_V1.txt", not k)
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
    body = "\r\n".join(["ABXVP_ORDER_REQ_V1", rid, CIDS[acct], login, srv(acct), action, sym, side, otype, "%.2f" % (lot if lot else LOTS[acct]), f % price, f % sl, f % tp,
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
            tot += max(0.0, sd * (r["price"] - r["sl"])) * r["vol"] * cval(acct)
    return round(tot, 2), n
FX_CACHE = {}
def usd_to(cur):
    """-> (multiplier USD->account currency, why). EUR: 1/EURUSD mid from an IC DEMO export (read-only); unavailable -> 1.0 (overstates EUR risk = conservative)."""
    cur = (cur or "USD").upper()
    if cur == "USD": return 1.0, "USD"
    if cur == "EUR":
        for ac in ACCOUNTS:
            if KIND.get(ac, "IC") != "IC": continue
            try:
                for r in lines(files(ac) / "ABXIC_TRADE_ACCOUNT_V1.txt", "ABXIC_TRADE_ACCOUNT_V1", CIDS[ac], 120):
                    if r[0] == "SPEC" and r[1] == "EURUSD" and len(r) == 18 and float(r[12]) > 0:
                        m = (float(r[12]) + float(r[13])) / 2; FX_CACHE["EURUSD"] = (m, time.time()); return 1.0 / m, "EURUSD_IC_%.5f" % m
            except Exception: pass
        c = FX_CACHE.get("EURUSD")
        if c and time.time() - c[1] < 86400: return 1.0 / c[0], "EURUSD_CACHED_%.5f" % c[0]
        return 1.0, "EURUSD_UNAVAILABLE_1to1_CONSERVATIVE"
    return None, "NO_FX_FOR_" + cur
def mpu_of(acct, a, sym):
    """Money (account currency) per 1.00 lot per 1.00 price move, from the broker: TICK row, else SPEC tick_value_loss/tick_size, else contract x USD->ccy (XXXUSD only)."""
    sp = (a.get("spec") or {}).get(sym) or {}
    if sp.get("mpu"): return sp["mpu"], "TICK_ROW"
    if sp.get("tsz") and sp.get("tvl"): return sp["tvl"] / sp["tsz"], "TICK_VALUE_LOSS/TICK_SIZE"
    if CENT_ACCT.get(acct): return None, "CENT_ACCOUNT_WITHOUT_TICK_ROW"
    if sp.get("contract") and sym.endswith("USD"):
        k, why = usd_to(a.get("currency"))
        if k: return sp["contract"] * k, "CONTRACT_x_" + why
        return None, why
    return None, "NO_TICK_VALUE"
def acct_open_risk(acct, vp, a, eq):
    """SL risk (account ccy) of this copier's own open positions + pendings, BOTH directions, all symbols. No SL / unknown tick value = the signal cap."""
    tot = 0.0; n = 0; nosl = 0
    for rows, m in ((vp["positions"], POS_SD), (vp["orders"], ORD_SD)):
        for r in rows:
            sd = m.get(r["type"])
            if sd is None: continue
            n += 1; mp = mpu_of(acct, a, r["sym"].split(".")[0])[0]
            if r["sl"] <= 0 or not mp: tot += sig_cap_pct(acct) * eq; nosl += 1; continue
            tot += max(0.0, sd * (r["price"] - r["sl"])) * r["vol"] * mp
    return round(tot, 2), n, nosl
def _eddi_fx(acct, a):
    """-> (USD per 1 account-currency unit, source). USC/100; EUR = live IC EURUSD mid, stale/missing -> 1.0 (same as ros_live_runner)."""
    cur = (a.get("currency") or "USD").upper()
    if CENT_ACCT.get(acct): return ((0.01, "USC_DIV_100") if cur == "USC" else (None, "UNSUPPORTED_CENT_CCY_" + cur))
    if cur == "USD": return 1.0, "USD"
    if cur == "EUR":
        try: p = os.environ.get("TG_EDDI_FX_QUOTES_FILE") or str(files("9839") / "ABUTRON_IC_QUOTES_V1.txt")
        except Exception: p = "/nonexistent/quotes"
        return ES5.fx_usd_per_eur(p)
    return None, "UNSUPPORTED_CCY_" + cur
def _eddi_plr_usd(acct, a, sym, fx):
    """USD loss per 1.00 lot per 1.00 price move. EUR account: XAUUSD is USD-quoted -> contract size (the UM EA has no TICK row, as in ROS); cent/USD: broker tick money x fx."""
    sp = (a.get("spec") or {}).get(sym) or {}
    if (a.get("currency") or "").upper() == "EUR": return (sp.get("contract") or XAU_CONTRACT) if sym.endswith("USD") else None
    m, _ = mpu_of(acct, a, sym); return m * fx if m else None
def calc_lot_eddi5(acct, a, vp, sym, nlegs, side=None, ent=None, sl=None, ntp=None, src=None):
    sp = a["spec"][sym]; info = dict(acct=acct, symbol=sym, source=src, currency=a.get("currency"))
    def skip(why): info.update(sizer="EDDI_5PCT", decision="SIZER_SKIP", skip_reason=why); return None, 0, info
    dist = abs(ent - sl) if (ent is not None and sl) else 0.0
    if dist <= 0: return skip("NO_SL_DISTANCE")
    fx, fxs = _eddi_fx(acct, a); info["fx_src"] = fxs
    if not fx: return skip("FX_" + str(fxs))
    plr = _eddi_plr_usd(acct, a, sym, fx)
    if not plr: return skip("NO_TICK_VALUE")
    risks = []
    for rows, m in ((vp["positions"], POS_SD), (vp["orders"], ORD_SD)):
        for r in rows:
            sd = m.get(r["type"])
            if sd is None: continue
            pl = _eddi_plr_usd(acct, a, r["sym"].split(".")[0], fx)
            risks.append(float("inf") if (r["sl"] <= 0 or not pl) else max(0.0, sd * (r["price"] - r["sl"])) * r["vol"] * pl)
    hard = min([x for x in (vp.get("maxlot"), sp.get("vmax"), LOT_MAX, LOTCAP.get(acct) or None) if x])
    if EDDI_LADDER: lot, legs, i2 = ES5.size_eddi_ladder(a.get("equity") or 0.0, fx, plr * dist, nlegs, sp.get("vmin") or 0.01, sp.get("vstep") or 0.01, hard, vp.get("free_margin"), vp.get("mpl", {}).get(bsym(acct, sym)), risks)
    else: lot, legs, i2 = ES5.size_eddi(a.get("equity") or 0.0, fx, plr * dist, nlegs, sp.get("vmin") or 0.01, sp.get("vstep") or 0.01, hard, vp.get("free_margin"),
                                  vp.get("mpl", {}).get(bsym(acct, sym)), risks, risk_pct=EDDI_RISK_PCT, cap_pct=EDDI_OPEN_CAP_PCT, block_pct=EDDI_BLOCK_PCT,
                                  floor_margin_frac=EDDI_FLOOR_MARGIN_FRAC, floor_max_pct=EDDI_FLOOR_MAX_PCT, margin_use=MARGIN_USE)
    info.update(i2); info.update(sl_dist=round(dist, 3), fx_src=fxs)
    if lot: ST.setdefault("last_eq", {})[acct] = a.get("equity") or 0.0
    if lot and info.get("ladder"):
        jlog("ladder_trades.jsonl", dict(source=src, acct=acct, total_lot=info["total_lot"], leg_lots=info["leg_lots"], sl_dist=info["sl_dist"], real_risk_pct=info["risk_pct_real"], risk_usd=info["risk_usd"],
                                         equity_usd=info["equity_usd"], margin_need=info.get("margin_need"), free_margin=info.get("free_margin"), open_risk_usd=info.get("open_risk_usd"), clamped=info.get("clamped_to_max")))
    if lot and info.get("floor"):
        jlog("floor_trades.jsonl", dict(source=src, acct=acct, lot=lot, legs=legs, sl_dist=info["sl_dist"], real_risk_pct=info["risk_pct_real"], risk_usd=info["risk_usd"], equity_usd=info["equity_usd"],
                                        margin_need=info.get("margin_need"), free_margin=info.get("free_margin"), first_position=(info.get("open_tickets") == 0), bypassed_cap=bool(info.get("floor_bypassed_open_risk_cap"))))
    return lot, legs, info
def calc_lot(acct, a, vp, sym, nlegs, side=None, ent=None, sl=None, ntp=None, src=None):
    if (EDDI_LADDER or EDDI_5PCT) and src in LADDER_SRCS: return calc_lot_eddi5(acct, a, vp, sym, nlegs, side=side, ent=ent, sl=sl, ntp=ntp, src=src)
    if SIZER_V2: return calc_lot_v2(acct, a, vp, sym, nlegs, side=side, ent=ent, sl=sl, ntp=ntp, src=src)
    return calc_lot_legacy(acct, a, vp, sym, nlegs, side=side, ent=ent, sl=sl, ntp=ntp)
def calc_lot_v2(acct, a, vp, sym, nlegs, side=None, ent=None, sl=None, ntp=None, src=None):
    sp = a["spec"][sym]; info = dict(acct=acct, symbol=sym, sizer="V2", source=src, currency=a.get("currency"))
    def skip(why, **kw): info.update(decision="SIZER_SKIP", skip_reason=why, **kw); return None, 0, info
    eq = a.get("equity") or 0.0
    if eq <= 0: return skip("NO_LIVE_EQUITY")
    ST.setdefault("last_eq", {})[acct] = eq
    step = sp.get("vstep") or 0.01; vmin = sp.get("vmin") or 0.01
    dist = abs(ent - sl) if (ent is not None and sl) else 0.0
    info.update(equity=round(eq, 2), sl_dist=round(dist, 5), legs_wanted=nlegs, vmin=vmin, vstep=step)
    if dist <= 0: return skip("NO_SL_DISTANCE")
    mpu, mwhy = mpu_of(acct, a, sym); info.update(money_per_lot_per_unit=mpu and round(mpu, 6), mpu_src=mwhy)
    if not mpu: return skip("NO_TICK_VALUE_" + mwhy)
    plr = dist * mpu                                     # risk of 1.00 lot at this SL, account currency
    rp = src_risk_pct(acct, src); scap = sig_cap_pct(acct) * eq; acap_pct = acct_cap_pct(acct)
    mult = max(1.0, nlegs / float(ntp)) if ntp else 1.0  # double lot (2 orders per TP) doubles the budget, still under the hard signal cap
    target = min(rp * eq * mult, scap)
    ref = max(dist, leg_ref_move(sym)); hard = min([x for x in (vp.get("maxlot"), sp.get("vmax"), LOT_MAX, LOTCAP.get(acct) or None, src_leg_max(src) or None) if x])
    legcap = math.floor(eq * LEG_CAP_RISK_PCT / (ref * mpu) / step + 1e-9) * step; legcap = round(max(vmin, min(legcap, hard)), 2)
    info.update(risk_pct=rp, target_risk=round(target, 2), signal_cap=round(scap, 2), signal_cap_pct=sig_cap_pct(acct), leg_max_lot=legcap, leg_cap_ref_move=ref, hard_max_lot=hard)
    lot = math.floor(target / (nlegs * plr) / step + 1e-9) * step; lot = round(min(lot, legcap), 2); legs = nlegs
    if lot < vmin - 1e-9:
        n = int((target + 1e-9) // (vmin * plr))
        if n >= 1: lot = round(vmin, 2); legs = min(n, nlegs); info["shrunk_legs"] = legs
        else:
            fr = vmin * plr; info.update(floor_risk=round(fr, 2))
            if not MIN_LOT_FLOOR: return skip("MIN_LOT_RISK_%.2f_ABOVE_TARGET_%.2f_FLOOR_OFF" % (fr, target))
            n = min(int((scap + 1e-9) // fr), FLOOR_LEGS if (ntp or nlegs) > 1 else 1, nlegs)
            if n < 1: return skip("MIN_LOT_%.2f_RISK_%.2f_%s_EXCEEDS_SIGNAL_CAP_%.0f%%_%.2f" % (vmin, fr, a.get("currency") or "", 100 * sig_cap_pct(acct), scap))
            lot = round(vmin, 2); legs = n; info.update(floor=True, floor_why="RISK_TARGET_BELOW_MIN_LOT")
            if n == 2: info["floor_legs"] = 2
    cur, nt, nosl = acct_open_risk(acct, vp, a, eq); allow = acap_pct * eq - cur; need = legs * lot * plr
    info.update(acct_open_risk=cur, acct_open_tickets=nt, acct_open_nosl=nosl, acct_cap=round(acap_pct * eq, 2), acct_cap_pct=acap_pct, acct_allow=round(allow, 2))
    if need > allow + 1e-9:
        l2 = math.floor(max(allow, 0) / (legs * plr) / step + 1e-9) * step
        if l2 >= vmin - 1e-9: lot = round(l2, 2); info["acct_cap_lot"] = lot
        else:
            n2 = int(max(allow, 0) // (vmin * plr))
            if n2 < 1: return skip("ACCOUNT_OPEN_RISK_%.2f_PLUS_MIN_%.2f_EXCEEDS_CAP_%.0f%%_%.2f" % (cur, vmin * plr, 100 * acap_pct, acap_pct * eq))
            lot = round(vmin, 2); legs = min(legs, n2); info["acct_cap_legs"] = legs
            if info.get("floor_legs") == 2 and legs < 2: info.pop("floor_legs", None)
    mpl = vp.get("mpl", {}).get(bsym(acct, sym)); free = vp.get("free_margin")
    if mpl and free is not None:
        mneed = legs * lot * mpl; budget = free * MARGIN_USE
        info.update(margin_per_lot=mpl, free_margin=round(free, 2), margin_need=round(mneed, 2), margin_budget=round(budget, 2))
        if mneed > budget:
            l2 = math.floor(budget / (legs * mpl) / step + 1e-9) * step
            if l2 >= vmin - 1e-9: lot = round(l2, 2); info["scaled_lot"] = lot
            else:
                n2 = int(budget // (mpl * vmin))
                if n2 < 1: info["decision"] = "NO_MARGIN"; return None, 0, info
                lot = round(vmin, 2); legs = min(legs, n2); info["scaled_legs"] = legs
    risk = legs * lot * plr
    if risk > scap + 1e-6 or lot > legcap + 1e-9 or lot < vmin - 1e-9: return skip("INTERNAL_CAP_CHECK_FAILED_%.2f" % risk)
    info.update(lot=lot, legs=legs, risk=round(risk, 2), risk_pct_of_equity=round(100 * risk / eq, 2)); return lot, legs, info
def calc_lot_legacy(acct, a, vp, sym, nlegs, side=None, ent=None, sl=None, ntp=None):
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
        rl = min(LOT_MAX, max(LOT_MIN, math.floor(eq * RISK_PCT / (dist * cval(acct) * max(1, ntp or nlegs)) / step + 1e-9) * step))
        info.update(risk_lot=round(rl, 2), risk_pct=RISK_PCT, sl_dist=round(dist, 2), risk_legs=ntp or nlegs, legacy_lot=round(lot, 2))
        if not UPG_LOGONLY: lot = rl
    cap = min([x for x in (vp.get("maxlot"), sp.get("vmax"), LOT_MAX if AUTO_LOT else None, LOTCAP.get(acct) or None) if x])
    lot = min(lot, cap)
    lot = round(max(vmin, math.floor(lot / step + 1e-9) * step), 2)
    if EXPO_CAP and upg:
        cur, ntk = open_risk(acct, vp, sym, side, eq); allow = EXPO_CAP_PCT * eq - cur; per = dist * cval(acct); need = nlegs * lot * per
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
                    fr = vmin * per; fcap = FLOOR_MAX_RISK_PCT_ULTIMA if (acct == "ULTIMA" and FLOOR_MAX_RISK_PCT_ULTIMA > 0) else float(os.environ.get("FLOOR_MAX_RISK_PCT_" + acct, "") or FLOOR_MAX_RISK_PCT)
                    info.update(floor=True, floor_why="EXPOSURE_CAP", floor_risk_usd=round(fr, 2), floor_max_risk_pct=fcap)
                    if fcap > 0 and fr > fcap * eq:
                        info.update(floor_skipped=True, floor_skip_reason="FLOOR_RISK_%.2f_USD_EXCEEDS_%.0f%%_OF_EQUITY_%.2f" % (fr, fcap * 100, fcap * eq), decision="FLOOR_SKIPPED"); return None, 0, info
                    nl_e = 1; l2 = vmin
                    if FLOOR_LEGS == 2 and (ntp or 0) > 1:
                        fit = int(fcap * eq // fr) if fcap > 0 else 2
                        if fit >= 2: nl_e = 2; info["floor_legs"] = 2
                        else: info["floor_second_leg_dropped"] = "FLOOR_RISK_%.2f_USD_x2_EXCEEDS_%.0f%%_OF_EQUITY_%.2f" % (2 * fr, fcap * 100, fcap * eq)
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
# ------------------------------------------------------------------ NOW heads-up instant market entry (David Walker 9 Dec 2026 09:55 SAST pt452u "YES BUY NOW OR SELL NOW";
# earlier: "if you see BUY NOW OR SELL NOW THAN THE BOT MUST DO THAT"). A fresh gold BUY NOW / SELL NOW heads-up opens MARKET legs at once on every copier account
# (same gates as place_signal: kill file, CRM row + portal switch via crm_login, EA guard/enabled, news filter, RISK_LOT sizing, exposure cap, min-lot floor, margin).
# Provisional SL = the source's typical SL distance (median of |NOW price - posted SL| in the channel history: PAT 11, FXTV 22, eddi 12), TP = 1R (leg 1) and 2R (leg 2).
# When the matching full signal (same family + side, posted within NOW_MATCH_SEC) arrives, NO new orders: leg 1 gets TP1, leg 2 the last TP, both the posted SL
# (an SL/TP that is already through price / inside the stop level is not applied - the provisional one stays and that is logged).
# Skips: stale (> TG_POLL_MAX_AGE_SEC), price moved > NOW_MAX_DRIFT from the posted NOW price, price already past the typical TP1 distance, duplicate NOW / already placed signal
# of the same family+side within NOW_DEDUP_SEC. Marker for the SMC bot: NOW_MARKER (JSON, see now_marker()). NOW_ENTRY=0 = log only.
NOW_ENTRY = os.environ.get("NOW_ENTRY", "0") == "1"
NOW_MATCH_SEC = int(os.environ.get("NOW_MATCH_SEC", "900")); NOW_DEDUP_SEC = int(os.environ.get("NOW_DEDUP_SEC", "600")); NOW_MAX_DRIFT = float(os.environ.get("NOW_MAX_DRIFT", "4.0"))
NOW_SL = {"pat": float(os.environ.get("NOW_SL_PAT", "11")), "fxtv": float(os.environ.get("NOW_SL_FXTV", "22")), "eddi": float(os.environ.get("NOW_SL_EDDI", "12"))}
NOW_TP1D = {"pat": 3.0, "fxtv": 4.0, "eddi": 4.0}   # typical TP1 distance of each source (history medians) -> "already past TP1" guard
NOW_TP_R = [float(x) for x in os.environ.get("NOW_TP_R", "1,2").split(",") if x.strip()]
NOW_FLOOR_ULTIMA = float(os.environ.get("NOW_FLOOR_MAX_RISK_PCT_ULTIMA", "0") or 0)   # David Walker 9 Dec 2026 10:42 SAST "Yes, allow 2 legs on Ultima even at about 13% risk": ULTIMA + NOW entries only.
# After calc_lot: if the result is the 0.01 min-lot floor with 1 leg (second leg dropped by the 10% floor cap, or only 1 leg fit), and 2 x 0.01 x SL distance (USD, compared
# to equity as the rest of the copier does, no EUR conversion) <= NOW_FLOOR_ULTIMA x equity -> 2 legs. 0 = off. Normal full signals and other accounts keep FLOOR_MAX_RISK_PCT.
NOW_MARKER = ROOT / "now_entries.json"; NOW_BLOCK_SEC = int(os.environ.get("NOW_BLOCK_SEC", "14400"))
def now_log(event, **kw): jlog("copier.log.jsonl", dict(event=event, **kw)); jlog("signals.jsonl", dict(signal=kw.get("now_id"), source=kw.get("source"), decision=event, **{k: v for k, v in kw.items() if k not in ("now_id", "source")}))
def now_marker():
    """/var/lib/abutron-tg/now_entries.json = {"updated_utc", "entries": [{now_id, source, family, symbol, side, now_price, ref_price, posted_utc, entered_utc,
    accounts_filled: [acct...], matched_signal, block_until_utc}]} - entries of the last 24 h with at least one filled NOW leg. The SMC bot should not add its own
    entry for the same symbol+side while now < block_until_utc (posted + NOW_BLOCK_SEC)."""
    out = []
    for nid, o in sorted(ST.get("now", {}).items(), key=lambda kv: kv[1]["t_post"]):
        filled = [a for a, ac in o.get("accts", {}).items() if any(l.get("order") not in (None, "0") for l in ac.get("legs", []))]
        if not filled or time.time() - o["t_post"] > 86400: continue
        out.append(dict(now_id=nid, source=o["source"], family=fam(o["source"]), symbol=o["symbol"], side=o["side"], now_price=o.get("now_price"), ref_price=o.get("ref"),
                        posted_utc=now_iso(o["t_post"]), entered_utc=o.get("entered_utc"), accounts_filled=filled, matched_signal=o.get("matched"), block_until_utc=now_iso(o["t_post"] + NOW_BLOCK_SEC)))
    tmp = NOW_MARKER.with_suffix(".tmp"); tmp.write_text(json.dumps(dict(updated_utc=now_iso(), entries=out), indent=1)); os.replace(tmp, NOW_MARKER)
async def now_entry(src, mid, h, tpost, edited=False):
    nid = "%s:%s" % (src, mid); side = h["side"]; f = fam(src)
    base = dict(now_id=nid, source=src, family=f, side=side, symbol=h["symbol"], now_price=h.get("price"), posted_utc=now_iso(tpost))
    if not NOW_ENTRY: now_log("NOW_SKIP_DISABLED", **base); return
    if edited: now_log("NOW_SKIP_EDITED", **base); return
    if (src == "pat" and not PAT_PLACE) or (src == "eddi" and not EDDI_PLACE) or src in SRC_LOG_ONLY: now_log("NOW_SKIP_SOURCE_LOG_ONLY", **base); return
    age = time.time() - tpost
    if age > POLL_MAX_AGE_SEC: now_log("NOW_SKIP_STALE", age_s=round(age, 1), **base); return
    NW = ST.setdefault("now", {})
    for k in [k for k, o in NW.items() if time.time() - o["t_post"] > 2 * 86400]: NW.pop(k, None)
    for k, o in NW.items():
        if fam(o["source"]) == f and o["side"] == side and 0 <= tpost - o["t_post"] < NOW_DEDUP_SEC: now_log("NOW_SKIP_DUPLICATE", dup_of=k, **base); return
    for k, o in ST["signals"].items():
        if fam(o["source"]) == f and o["sig"]["side"] == side and time.time() - o["t"] < NOW_DEDUP_SEC: now_log("NOW_SKIP_SIGNAL_ALREADY_PLACED", dup_of=k, **base); return
    if NEWS_ON:
        nb = news_block(tpost)
        if nb: now_log("NOW_SKIP_NEWS_WINDOW", news=nb["title"], **base); return
    sld = NOW_SL.get(f, 12.0); tp1d = NOW_TP1D.get(f, 4.0); sd = 1 if side == "BUY" else -1; sym = h["symbol"]
    nw = dict(source=src, side=side, symbol=sym, now_price=h.get("price"), t_post=tpost, t=time.time(), accts={}, matched=None, sl_dist=sld)
    NW[nid] = nw; save_state(ST)
    tags = PAT_TAGS if src == "pat" else FXTV_TAGS; dec = {}
    for acct in ACCOUNTS:
        try:
            if killed(acct): dec[acct] = "SKIP_KILL_SWITCH"; continue
            if not acct_source_ok(acct, src): dec[acct] = "SKIP_SOURCE_NOT_ALLOWED_FOR_ACCOUNT"; continue
            if sym not in prof(acct)["syms"]: dec[acct] = "SKIP_SYMBOL_NOT_ON_%s_TERMINAL" % KIND.get(acct, "IC"); continue
            login = crm_login(acct); a = read_acct(acct); vp = read_vp(acct)
            if PLACE_ORDERS and not vp["enabled"]: dec[acct] = "SKIP_EA_VP_NOT_ENABLED"; continue
            sp = a["spec"].get(sym)
            if not sp: dec[acct] = "SKIP_NO_PRICE"; continue
            px = sp["ask"] if side == "BUY" else sp["bid"]; ref = h.get("price") or nw.setdefault("ref", px)
            if h.get("price"): nw["ref"] = ref
            drift = sd * (px - ref)
            if drift >= tp1d: dec[acct] = "NOW_SKIP_PAST_TP1_%.2f" % px; continue
            if abs(drift) > NOW_MAX_DRIFT: dec[acct] = "NOW_SKIP_PRICE_MOVED_%.2f_vs_%.2f" % (px, ref); continue
            xd = xdup_find(acct, nid, dict(symbol=sym, side=side, entry=px, entry_lo=px, entry_hi=px))
            if xd: dec[acct] = "NOW_SKIP_CROSS_CHANNEL_DUPLICATE_OF_" + xd; xdup_log(acct, nid, src, dict(symbol=sym, side=side, entry=px), xd); continue
            room = MAX_PER_ACCT - len(vp["orders"]) - len(vp["positions"])
            dg = sp.get("digits", 2); sl = round(px - sd * sld, dg); tps = [round(px + sd * sld * r, dg) for r in NOW_TP_R] or [round(px + sd * sld, dg)]
            lot, nl, linfo = calc_lot(acct, a, vp, sym, len(tps), side=side, ent=px, sl=sl, ntp=len(tps), src=src); jlog("orders.jsonl", dict(kind="LOT_CALC", signal=nid, now=True, **linfo))
            if lot and not SIZER_V2 and acct == "ULTIMA" and NOW_FLOOR_ULTIMA > 0 and nl < 2 and len(tps) >= 2 and (linfo.get("floor") or linfo.get("expo_legs") is not None):
                vmin_u = sp.get("vmin") or 0.01; eq_u = linfo.get("equity") or 0.0; two = 2 * vmin_u * sld * XAU_CONTRACT
                mpl_u = vp.get("mpl", {}).get(bsym(acct, sym)); free_u = vp.get("free_margin")
                m_ok = not (mpl_u and free_u is not None) or 2 * vmin_u * mpl_u <= free_u * MARGIN_USE + 1e-9   # never add a leg the margin check would not allow
                if abs(lot - vmin_u) < 1e-9 and eq_u > 0 and two <= NOW_FLOOR_ULTIMA * eq_u + 1e-9 and m_ok:
                    nl = 2; linfo.update(now_ultima_2leg=True, now_2leg_risk_usd=round(two, 2), now_2leg_cap_pct=NOW_FLOOR_ULTIMA, now_2leg_risk_pct_of_equity=round(100 * two / eq_u, 2))
                    jlog("orders.jsonl", dict(kind="NOW_ULTIMA_2LEG", signal=nid, acct=acct, equity=eq_u, two_leg_risk_usd=round(two, 2), cap_pct=NOW_FLOOR_ULTIMA))
            if not lot and linfo.get("decision") == "SIZER_SKIP": dec[acct] = "NOW_SKIP_SIZER_" + linfo["skip_reason"]; continue
            if not lot: dec[acct] = "NOW_SKIP_EXPOSURE_CAP" if linfo.get("decision") == "EXPOSURE_CAP" else ("NOW_SKIP_FLOOR_MAX_RISK" if linfo.get("decision") == "FLOOR_SKIPPED" else "NOW_SKIP_MARGIN"); continue
            plan = list(range(len(tps)))[:min(nl, max(room, 0))]
            if not plan: dec[acct] = "NOW_SKIP_CAP_9_FULL"; continue
            legs = []
            for _li, j in enumerate(plan):
                rid, ack = await send(acct, login, "OPEN", sym, side, "MARKET", px, sl, tps[j], "0", int(time.time()) + PEND_SEC, tags[j], nid, lot=(linfo["leg_lots"][_li] if linfo.get("leg_lots") and _li < len(linfo["leg_lots"]) else lot))
                legs.append(dict(tag=tags[j], tp=tps[j], sl=sl, request_id=rid, type="MARKET", status=(ack or {}).get("status", "TIMEOUT"),
                                 reason=(ack or {}).get("reason"), order=(ack or {}).get("order"), price=(ack or {}).get("price")))
            nw["accts"][acct] = dict(legs=legs, entry=px, sl=sl, tps=tps, lot=lot)
            risk = round(sum(lot * sld * XAU_CONTRACT for l in legs if l["status"] in ("FILLED", "PLACED", "DRY")), 2)
            dec[acct] = "NOW_ENTRY_MARKET_%d_LEGS lot=%.2f px=%.2f sl=%.2f tp=%s risk_usd=%.2f risk_pct=%.1f" % (sum(1 for l in legs if l["status"] in ("FILLED", "PLACED", "DRY")), lot, px, sl,
                                                                                                  "/".join("%.2f" % tps[j] for j in plan), risk, 100 * risk / max(linfo.get("equity") or 1, 1e-9))
        except Refuse as ex: dec[acct] = "REFUSED_" + str(ex)
        except Exception as ex: dec[acct] = "ERROR_" + type(ex).__name__ + ":" + str(ex)[:120]
    nw["entered_utc"] = now_iso(); nw["decisions"] = dec; save_state(ST)
    now_log("NOW_ENTRY" if any(str(v).startswith("NOW_ENTRY") for v in dec.values()) else "NOW_SKIP_ALL_ACCOUNTS", sl_dist=sld, tp_r=NOW_TP_R, ref_price=nw.get("ref"), accounts=dec, **base)
    try: now_marker()
    except Exception as ex: jlog("errors.jsonl", dict(where="now_marker", err=type(ex).__name__ + ":" + str(ex)[:200]))
def now_find(src, sig, t_post):
    for k, o in sorted(ST.get("now", {}).items(), key=lambda kv: -kv[1]["t_post"]):
        if o.get("matched") or fam(o["source"]) != fam(src) or o["side"] != sig["side"] or o["symbol"] != sig["symbol"]: continue
        if not (-60 <= t_post - o["t_post"] <= NOW_MATCH_SEC): continue
        if any(l.get("order") not in (None, "0") for ac in o["accts"].values() for l in ac.get("legs", [])): return k
    return None
async def now_update(acct, nid, sid, sig, entry, is_pat):
    """Full signal for a NOW entry: set SL/TP on this account's NOW legs (no new orders). leg 1 -> TP1, leg 2 -> last TP."""
    nw = ST["now"][nid]; ac = nw["accts"][acct]; tags = PAT_TAGS if is_pat else FXTV_TAGS
    login = crm_login(acct); a = read_acct(acct); vp = read_vp(acct); sp = a["spec"].get(sig["symbol"])
    if not sp: return "NOW_UPDATE_NO_PRICE"
    buy = sig["side"] == "BUY"; bid, ask = sp["bid"], sp["ask"]; point = sp.get("point") or 0.01; stopd = sp.get("stops", 0) * point + 2 * point
    tps = sig["tps"]; n = len(tps); newsl = sig["sl"]
    sl_ok = (newsl < bid - stopd) if buy else (newsl > ask + stopd)
    placed = [l for l in ac["legs"] if l.get("order") not in (None, "0")]
    rows = {}
    for p in vp["positions"]: rows[p["ident"]] = p; rows[p["ticket"]] = p
    out = []; legs = []
    for i, l in enumerate(placed):
        ti = 0 if i == 0 else n - 1
        tp = tps[ti]; ntag = tags[ti]
        legs.append(dict(l, tag=ntag, now_tag=l["tag"], tp=tp))
        row = rows.get(l["order"])
        if not row: out.append("%s:CLOSED" % l["tag"]); continue
        tp_ok = (tp > bid + stopd) if buy else (tp < ask - stopd)
        use_sl = newsl if sl_ok else row["sl"]; use_tp = tp if tp_ok else row["tp"]
        if abs(use_sl - row["sl"]) < 1e-6 and abs(use_tp - row["tp"]) < 1e-6: out.append("%s:UNCHANGED" % l["tag"]); continue
        _, ak = await send(acct, login, "SLTP", row["sym"], sl=use_sl, tp=use_tp, ticket=row["ticket"], tag=l["tag"], sid=sid)
        out.append("%s:sl=%.2f%s,tp=%.2f%s:%s" % (l["tag"], use_sl, "" if sl_ok else "(PROVISIONAL_KEPT)", use_tp, "" if tp_ok else "(PROVISIONAL_KEPT)", (ak or {}).get("status", "TIMEOUT")))
    entry["accts"][acct] = dict(legs=legs, be_done=False, type="MARKET", entry=ac.get("entry"), now_of=nid, last_tag=(legs[-1]["tag"] if legs else None), map="NOW_%d_LEGS_TP1_LAST_of_%d" % (len(legs), n))
    if not sl_ok: jlog("copier.log.jsonl", dict(event="NOW_SKIP_SL_INVALID_KEPT_PROVISIONAL", now_id=nid, signal=sid, acct=acct, posted_sl=newsl, bid=bid, ask=ask))
    return "NOW_SLTP_UPDATED " + " ".join(out)
def same_signal(a, b): return a["symbol"] == b["symbol"] and a["side"] == b["side"] and abs(a["entry"] - b["entry"]) < 1e-6 and abs(a["sl"] - b["sl"]) < 1e-6
async def place_signal(src, msg_id, sig, t_post, dbl=False):
    sid = "%s:%s" % (src, msg_id)
    rec = dict(signal=sid, source=src, msg_id=msg_id, posted_utc=now_iso(t_post), **sig)
    if sig.get("error") or not sig.get("tps"): jlog("signals.jsonl", dict(rec, decision="SKIP_" + (sig.get("error") or "NO_VALID_TP"))); return
    if sig["symbol"] not in TSYM: jlog("signals.jsonl", dict(rec, decision="SKIP_SYMBOL_NOT_ON_ANY_TERMINAL")); return
    if src in SRC_LOG_ONLY: jlog("signals.jsonl", dict(rec, decision="LOG_ONLY_SOURCE_DROPPED")); return
    if src == "pat" and not PAT_PLACE: jlog("signals.jsonl", dict(rec, decision="LOG_ONLY_PAT_PLACEMENT_OFF")); return
    if src == "eddi" and not EDDI_PLACE: jlog("signals.jsonl", dict(rec, decision="LOG_ONLY_EDDI_PLACEMENT_OFF")); return
    if src == "unitedkings" and not UK_PLACE: jlog("signals.jsonl", dict(rec, decision="LOG_ONLY_UK_PLACEMENT_OFF")); return
    if src == "chartanalysis" and not CA_PLACE: jlog("signals.jsonl", dict(rec, decision="LOG_ONLY_CA_PLACEMENT_OFF")); return
    if src == "puprime" and not PP_PLACE: jlog("signals.jsonl", dict(rec, decision="LOG_ONLY_PUPRIME_PLACEMENT_OFF")); return
    if src == "rex" and not REX_PLACE: jlog("signals.jsonl", dict(rec, decision="LOG_ONLY_REX_PLACEMENT_OFF")); return
    for osid, o in ST["signals"].items():
        if time.time() - o["t"] < DEDUP_SEC and fam(o["source"]) == fam(src) and same_signal(o["sig"], sig):   # same source only (FXTV <-> FXTradingVision count as one; PAT is separate)
            jlog("signals.jsonl", dict(rec, decision="SKIP_DUPLICATE_OF", dup_of=osid)); return
    now_id = now_find(src, sig, t_post) if NOW_ENTRY else None   # pt452u: the NOW heads-up already opened this trade -> update its SL/TP instead of opening a duplicate
    if now_id:
        rec["now_of"] = now_id; ST["now"][now_id]["matched"] = sid
        if fam(src) == "fxtv" and DBL_ENABLE and dbl_state(): dbl_disarm("USED_BY_NOW_MATCH_%s" % sid)
    if NEWS_ON and not now_id:
        nb = news_block(t_post if time.time() - t_post < 600 else None)
        if nb:
            rec["news_block"] = dict(title=nb["title"], event_utc=now_iso(nb["t"]))
            if not UPG_LOGONLY: jlog("signals.jsonl", dict(rec, decision="SKIP_NEWS_WINDOW")); return
    dbl_from = None
    if fam(src) == "fxtv" and DBL_ENABLE and not now_id:
        arm = dbl_state()
        if arm:
            if t_post - arm["t"] <= DBL_WINDOW_SEC:
                dbl = True; dbl_from = arm.get("sid")
                dbl_disarm("USED_BY_%s" % sid)
            else: dbl_disarm("EXPIRED_BEFORE_%s" % sid)
    if dbl: rec["double_lot"] = True; rec["double_from"] = dbl_from or "IN_SIGNAL"
    entry = dict(source=src, t=time.time(), sig=sig, accts={}, **(dict(now_of=now_id) if now_id else {}))
    ST["signals"][sid] = entry; save_state(ST)
    decisions = {}
    zone_rows = EZ.prepare(t_post) if (EDDI_ZONE_FILTER and src == "eddi") else None
    zone_log = {}
    for acct in ACCOUNTS:
        try:
            if killed(acct): decisions[acct] = "SKIP_KILL_SWITCH"; continue
            if not acct_source_ok(acct, src): decisions[acct] = "SKIP_SOURCE_NOT_ALLOWED_FOR_ACCOUNT"; continue
            if sig["symbol"] not in prof(acct)["syms"]: decisions[acct] = "SKIP_SYMBOL_NOT_ON_%s_TERMINAL" % KIND.get(acct, "IC"); continue
            if now_id and any(l.get("order") not in (None, "0") for l in ST["now"][now_id]["accts"].get(acct, {}).get("legs", [])):
                decisions[acct] = await now_update(acct, now_id, sid, sig, entry, src == "pat"); continue
            xd = xdup_find(acct, sid, sig, skip_ids=((now_id,) if now_id else ()))
            if xd: decisions[acct] = "SKIP_CROSS_CHANNEL_DUPLICATE_OF_" + xd; xdup_log(acct, sid, src, sig, xd); continue
            if now_id and NEWS_ON and news_block(t_post if time.time() - t_post < 600 else None): decisions[acct] = "SKIP_NEWS_WINDOW"; continue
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
            if src in ("unitedkings", "rex", "chartanalysis", "puprime") and ((sig["side"] == "BUY" and sp["bid"] >= sig["tps"][0]) or (sig["side"] == "SELL" and sp["ask"] <= sig["tps"][0])): decisions[acct] = "SKIP_TP1_ALREADY_REACHED"; continue   # past-TP1 guard (UK posts are zones; never enter once TP1 is through)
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
            if EDDI_ZONE_FILTER and src == "eddi":
                zd = EZ.zone_decision(zone_rows, int(t_post), side, ent) if zone_rows else dict(decision="SKIP_ZONE_NO_DATA", why="BARS_UNREADABLE", side=side, price=ent)
                zone_log[acct] = zd
                if zd["decision"] != "OK":
                    decisions[acct] = zd["decision"]
                    jlog("copier.log.jsonl", dict(event="EDDI_ZONE_SKIP", signal=sid, acct=acct, **zd)); continue
            lot, nl, linfo = calc_lot(acct, a, vp, sig["symbol"], len(plan), side=side, ent=ent, sl=sl, ntp=len(tps), src=src); jlog("orders.jsonl", dict(kind="LOT_CALC", signal=sid, double_lot=bool(dbl and not is_pat), **linfo))
            if not lot: decisions[acct] = ("SKIP_SIZER_" + linfo["skip_reason"]) if linfo.get("decision") == "SIZER_SKIP" else ("SKIP_EXPOSURE_CAP" if linfo.get("decision") == "EXPOSURE_CAP" else ("SKIP_FLOOR_MAX_RISK" if linfo.get("decision") == "FLOOR_SKIPPED" else "SKIP_MARGIN")); continue
            if linfo.get("floor_legs") == 2 and len(plan) > 1 and nl == 2: plan = [plan[0], [p for p in plan if p[0] == len(tps) - 1][0]]   # floor: TP1 leg + last-TP leg
            plan = plan[:nl]
            if len(plan) > room:
                jlog("orders.jsonl", dict(kind="DBL_CAP", signal=sid, acct=acct, room=room, wanted=len(plan), placed=room)); plan = plan[:room]
            oexp = int(time.time()) + PEND_SEC
            legs = []
            for _li, (j, cp) in enumerate(plan):
                tp = tps[j]; extra = dict(copy=cp) if cp == 2 else {}
                if (side == "BUY" and tp <= ent) or (side == "SELL" and tp >= ent): legs.append(dict(tag=tags[j], skipped="TP_ALREADY_PASSED", **extra)); continue
                rid, ack = await send(acct, login, "OPEN", sig["symbol"], side, otype, ent, sl, tp, "0", oexp, tags[j], sid, lot=(linfo["leg_lots"][_li] if linfo.get("leg_lots") and _li < len(linfo["leg_lots"]) else lot))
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
    if zone_log: rec["eddi_zone"] = zone_log
    jlog("signals.jsonl", dict(rec, decision=decisions))
    if now_id:
        jlog("copier.log.jsonl", dict(event="NOW_SLTP_UPDATED", now_id=now_id, signal=sid, sl=sig["sl"], tps=sig["tps"], accounts=decisions))
        try: now_marker()
        except Exception as ex: jlog("errors.jsonl", dict(where="now_marker", err=type(ex).__name__ + ":" + str(ex)[:200]))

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
            if not acct_source_ok(acct, src): res[acct] = "SKIP_SOURCE_NOT_ALLOWED_FOR_ACCOUNT"; continue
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
            if killed(acct) or not PLACE_ORDERS or not (files(acct) / "ABXVP_STATE_V1.txt").exists(): continue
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
            if killed(acct) or not PLACE_ORDERS or not (files(acct) / "ABXVP_STATE_V1.txt").exists(): continue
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
            if killed(acct) or not PLACE_ORDERS or not (files(acct) / "ABXVP_STATE_V1.txt").exists(): continue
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
            if killed(acct) or not PLACE_ORDERS or not (files(acct) / "ABXVP_STATE_V1.txt").exists(): continue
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
            try:   # V2 sizing preview: 3 legs, $5 stop at the current mid
                _sp = a["spec"].get("XAUUSD") or {}; _m = (_sp.get("bid", 0) + _sp.get("ask", 0)) / 2
                nl = calc_lot(acct, a, vp, "XAUUSD", 3, side="BUY", ent=_m, sl=_m - 5.0, ntp=3)[:2] if _m > 0 else None
            except Exception: nl = None
            s["accounts"][acct] = dict(auto_lot_now=nl, kind=KIND.get(acct, "IC"), lot=LOTS[acct], ea_version=vp["version"], enabled=vp["enabled"], killed_ea=vp["killed"], kill_file=killed(acct),
                                       orders=len(vp["orders"]), positions=len(vp["positions"]), equity=a["equity"],
                                       vip_open_pl=round(sum(p["profit"] for p in vp["positions"]), 2), by_source=by_source(acct, vp),
                                       exposure=dict(buy=open_risk(acct, vp, "XAUUSD", "BUY", a["equity"])[0], sell=open_risk(acct, vp, "XAUUSD", "SELL", a["equity"])[0], cap=round(EXPO_CAP_PCT * a["equity"], 2)))
        except Exception as ex: s["accounts"][acct] = dict(error=str(ex)[:120], kill_file=killed(acct))
    for acct in ACCOUNTS:   # pt444u: per-account portal switch state
        try:
            on_, why_ = acct_switch(acct); s["accounts"].setdefault(acct, {}).update(switch="ON" if on_ else "OFF", switch_reason=why_)
        except Exception: pass
    try:   # SMC bot (abutron-smc-bot.service) status, merged read-only
        s["smc"] = json.loads((ROOT / "smc_status.json").read_text())
    except Exception as ex: s["smc"] = dict(error="no smc_status.json: " + type(ex).__name__)
    s["min_lot_floor"] = MIN_LOT_FLOOR
    s["sizer_v2"] = dict(on=SIZER_V2, risk_pct=RISK_PCT, leg_cap_risk_pct=LEG_CAP_RISK_PCT, xau_leg_ref_move=leg_ref_move("XAUUSD"),
                         signal_cap_pct={ac: sig_cap_pct(ac) for ac in ACCOUNTS}, acct_open_cap_pct={ac: acct_cap_pct(ac) for ac in ACCOUNTS},
                         src_risk_pct={k[len("SRC_RISK_PCT_"):]: v for k, v in os.environ.items() if k.startswith("SRC_RISK_PCT_")},
                         src_leg_max_lot={k[len("SRC_LEG_MAX_LOT_"):]: v for k, v in os.environ.items() if k.startswith("SRC_LEG_MAX_LOT_")})
    s["sources_log_only"] = sorted(SRC_LOG_ONLY); s["xdup"] = dict(on=XDUP_ON, window_sec=XDUP_WINDOW_SEC, tol_xau=xdup_tol("XAUUSD"))
    s["routing"] = {ac: (os.environ.get("ACCT_%s_SOURCES" % ac) or "ALL") for ac in ACCOUNTS}
    tmp = ROOT / "status.tmp"; tmp.write_text(json.dumps(s, indent=1)); os.replace(tmp, ROOT / "status.json")
    try: ultima_status(s)
    except Exception as ex: jlog("errors.jsonl", dict(where="ultima_status", err=str(ex)[:200]))
def ultima_status(s):
    """Sanitised state for the client portal (no balances, no login): TRADING only when the live EA is enabled, guarded and algo trading is on."""
    out = dict(t=int(time.time()), accounts={}); SW = {}
    for acct in ACCOUNTS:
        if KIND.get(acct) != "UM": continue
        a = s["accounts"].get(acct, {}); SW[acct] = um_switch(CIDS[acct])
        out["accounts"][acct] = dict(cid=CIDS[acct], trading=bool(SW[acct][0] and "error" not in a and a.get("enabled") and not a.get("killed_ea") and not a.get("kill_file") and PLACE_ORDERS),
                                     reason=(("TERMINAL_NOT_RUNNING" if "No such file" in str(a.get("error", "")) else str(a.get("error", ""))[:60]) if "error" in a else ("KILL_SWITCH" if a.get("kill_file") or a.get("killed_ea") else ("" if a.get("enabled") else "EA_NOT_ENABLED"))))
    for acct_, (on_, why_) in SW.items():   # portal switch state wins the reported reason
        out["accounts"][acct_]["switch"] = "ON" if on_ else "OFF"
        if not on_: out["accounts"][acct_]["reason"] = why_
    for acct_, (on_, why_) in SW.items():   # David Walker 9 Dec 2026 13:10 SAST ("IF THERE IS A PROBLEM FIX IT"): flag a pause the user did NOT make
        a_ = out["accounts"][acct_]; r_ = None
        if not on_ and why_ == "PORTAL_SWITCH_OFF":
            try:
                db_ = sqlite3.connect("file:%s?mode=ro" % CRM_DB, uri=True, timeout=3)
                try: r_ = db_.execute("SELECT desired_enabled,effective_enabled,last_error,updated_at FROM apex_trade_controls WHERE connection_id=?", (CIDS[acct_],)).fetchone()
                finally: db_.close()
            except Exception: r_ = None
            if r_ and r_[0] == 1 and r_[1] == 0:
                rc_ = str(r_[2] or "") in ("BROKER_HEARTBEAT_TEMPORARILY_MISSING", "BROKER_HEARTBEAT_TIMEOUT")
                a_.update(reason="PAUSED_NOT_BY_USER:" + str(r_[2] or "UNKNOWN")[:48], paused_by_user=False, paused_since=r_[3],
                          alert="ULTIMA_PAUSED_NOT_BY_USER" + ("_BROKER_RECONNECT_AUTO_RESUME_PENDING" if rc_ else ""))
            elif r_ and r_[0] == 0: a_["paused_by_user"] = True
        k_ = a_.get("alert", "")
        if UM_ALERT_LAST.get(acct_, "") != k_:
            try: jlog("ultima_alerts.jsonl", dict(acct=acct_, alert=k_ or "ULTIMA_ALERT_CLEARED", reason=a_.get("reason", ""), switch=a_.get("switch")))
            except Exception: pass
        UM_ALERT_LAST[acct_] = k_
    ULTIMA_STATUS.parent.mkdir(exist_ok=True)
    tmp = ULTIMA_STATUS.with_suffix(".tmp"); tmp.write_text(json.dumps(out)); os.chmod(tmp, 0o644); os.replace(tmp, ULTIMA_STATUS)

async def housekeeping(meta):
    while True:
        for acct in ACCOUNTS:
            try:
                if files(acct).is_dir(): sync_flags(acct)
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

async def rex_cancel_reply(mid, reply_to, text):
    """REX 'cancel' / 'no longer valid' post. Acts ONLY when it is a reply to a REX trade setup the copier placed/logged (sid rex:<setup id>):
    cancels that setup's still-PENDING orders on each account (never positions). Not a reply / unknown setup -> logged only."""
    base = dict(source="rex", msg_id=mid, followup=dict(kind="CANCEL"), reply_to=reply_to)
    if not reply_to:
        jlog("followups.jsonl", dict(base, result="REX_CANCEL_NOT_A_REPLY_LOGGED_ONLY")); return
    sid = "rex:%s" % reply_to; o = ST["signals"].get(sid)
    if not o:
        jlog("followups.jsonl", dict(base, signal=sid, result="REX_CANCEL_REPLY_TO_UNKNOWN_SETUP_LOGGED_ONLY")); return
    res = {}
    for acct in ACCOUNTS:
        try:
            if killed(acct): res[acct] = "SKIP_KILL_SWITCH"; continue
            if not acct_source_ok(acct, "rex"): res[acct] = "SKIP_SOURCE_NOT_ALLOWED_FOR_ACCOUNT"; continue
            vp = read_vp(acct); pend = [x for x in own_tickets(acct, sid, vp) if x[1] == "ord"]
            if not pend: res[acct] = "NOTHING_PENDING"; continue
            login = crm_login(acct); acts = []
            for l, kind, row in pend:
                _, ak = await send(acct, login, "CANCEL", row["sym"], ticket=row["ticket"], tag=l["tag"], sid=sid)
                acts.append((l["tag"], "CANCEL", (ak or {}).get("status")))
            res[acct] = acts
        except Refuse as ex: res[acct] = "REFUSED_" + str(ex)
        except Exception as ex: res[acct] = "ERROR_" + type(ex).__name__ + ":" + str(ex)[:120]
    o.setdefault("rex_cancelled", now_iso()); save_state(ST)
    jlog("followups.jsonl", dict(base, signal=sid, result=res))

async def handle_text(src, mid, text, tpost, edited=False, reply_to=None):
    if src == "rex":   # REX: trade-setup posts only; cancel replies to a setup cancel that setup's pendings; everything else ignored
        sig = parse_rex_signal(text)
        if sig:
            if edited: jlog("signals.jsonl", dict(signal="rex:%s" % mid, source=src, msg_id=mid, decision="EDIT_IGNORED_SIGNAL")); return
            if sig.get("error"): jlog("signals.jsonl", dict(signal="rex:%s" % mid, source=src, msg_id=mid, posted_utc=now_iso(tpost), decision="SKIP_" + sig["error"], symbol=sig.get("symbol"), side=sig.get("side")))
            else: await place_signal(src, mid, sig, tpost)
            return
        if parse_rex_cancel(text):
            await rex_cancel_reply(mid, reply_to, text)
        return
    if src == "eddi":   # backtest parser; the channel posts no BE/close follow-ups (none in its history) -> logged only, never applied
        sig = parse_eddi_signal(text)
        if sig:
            if sig.get("error"): jlog("signals.jsonl", dict(signal="eddi:%s" % mid, source=src, msg_id=mid, posted_utc=now_iso(tpost), decision="SKIP_" + sig["error"], symbol=sig.get("symbol"), side=sig.get("side")))
            else: await place_signal(src, mid, sig, tpost)
            return
        h = parse_now_headsup(text)
        if h: await now_entry(src, mid, h, tpost, edited); return
        for f in parse_followup(text) or []:
            jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=f, result="LOGGED_ONLY_EDDI"))
        return
    if src == "unitedkings":   # zone signals; heads-ups / promos / results are not signals; follow-ups logged only
        sig = parse_uk_signal(text)
        if sig:
            if edited: jlog("signals.jsonl", dict(signal="unitedkings:%s" % mid, source=src, msg_id=mid, decision="EDIT_IGNORED_SIGNAL")); return
            if sig.get("error"): jlog("signals.jsonl", dict(signal="unitedkings:%s" % mid, source=src, msg_id=mid, posted_utc=now_iso(tpost), decision="SKIP_" + sig["error"], symbol=sig.get("symbol"), side=sig.get("side")))
            else: await place_signal(src, mid, sig, tpost)
            return
        for f in parse_uk_followup(text) or []:
            jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=f, result="LOGGED_ONLY_UK"))
        return
    if src in ("chartanalysis", "puprime"):   # ADD2: full zone signals only; heads-ups / results / promos ignored; follow-ups logged only
        sig = (parse_chartanalysis_signal if src == "chartanalysis" else parse_puprime_signal)(text)
        if sig:
            if edited: jlog("signals.jsonl", dict(signal="%s:%s" % (src, mid), source=src, msg_id=mid, decision="EDIT_IGNORED_SIGNAL")); return
            if sig.get("error"): jlog("signals.jsonl", dict(signal="%s:%s" % (src, mid), source=src, msg_id=mid, posted_utc=now_iso(tpost), decision="SKIP_" + sig["error"], symbol=sig.get("symbol"), side=sig.get("side")))
            else: await place_signal(src, mid, sig, tpost)
        return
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
        h = parse_now_headsup(text)
        if h: await now_entry(src, mid, h, tpost, edited); return
        for f in parse_pat_followup(text) or []:
            if f["kind"] == "CLOSE_ALL" and PAT_PLACE: await apply_followup(src, mid, f)
            else: jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=f, result="LOGGED_ONLY"))
        return
    sig = parse_signal(text)
    dl = parse_double_lot(text) if (fam(src) == "fxtv" and DBL_ENABLE and src not in SRC_LOG_ONLY) else None
    if sig:
        if edited:   # an edited signal is never placed again
            jlog("signals.jsonl", dict(signal="%s:%s" % (src, mid), source=src, msg_id=mid, decision="EDIT_IGNORED_SIGNAL")); return
        await place_signal(src, mid, sig, tpost, dbl=(dl == "SELF")); return
    h = parse_now_headsup(text)
    if h: await now_entry(src, mid, h, tpost, edited)   # NOW legs are never doubled; a "double lot" in the same post still arms the next signal
    if dl == "ARM":
        sid = "%s:%s" % (src, mid); d = ST.setdefault("dbl_arm", {}).setdefault("fxtv", {})
        if sid in d.get("seen", []): return   # same post seen again (mirror handled separately by text+time, or restart)
        dup = d.get("armed") and d.get("text") == " ".join(text.split()).lower() and abs(tpost - d.get("t", 0)) <= 600
        d["seen"] = (d.get("seen", []) + [sid])[-100:]
        if dup:
            save_state(ST); jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=dict(kind="DOUBLE_LOT"), result="MIRROR_DUPLICATE_OF_%s" % d.get("sid"))); return
        d.update(armed=True, t=tpost, sid=sid, source=src, msg_id=mid, text=" ".join(text.split()).lower(), armed_t=now_iso())
        save_state(ST); jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=dict(kind="DOUBLE_LOT"), result="ARMED_NEXT_NEW_TRADE_IDEA_WITHIN_%ds" % DBL_WINDOW_SEC, edited=edited)); return
    for f in parse_followup(text) or []:   # a NOW post may also carry an instruction ("MOVE SL TO 3990 OPEN EXTRA GOLD SELLS NOW"); OPEN_MORE stays log-only
        if f["kind"] in ("BE", "SL_TO", "CLOSE_ALL", "CLOSE_TP", "CANCEL"): await apply_followup(src, mid, f)
        else: jlog("followups.jsonl", dict(source=src, msg_id=mid, followup=f, result="LOGGED_ONLY"))

# ---- David 9 Dec 2026 00:32 SAST: backup polling. Telegram push (events) sometimes arrives late/bursts (up to ~60 s). Every POLL_SEC a READ-ONLY get_messages (min_id=newest seen) runs on ONLY the signal chats and feeds new ids
# through the same handler. One shared seen-set (ST["msg_seen"][src], persisted) gates push AND poll, under the same lock, so nothing is traded twice. Nothing is ever sent/joined/left/reacted.
POLL_SEC = float(os.environ.get("TG_POLL_SEC", "5")); POLL_MAX_AGE_SEC = int(os.environ.get("TG_POLL_MAX_AGE_SEC", "180")); POLL_LIMIT = 20
PSTAT = dict(polls=0, recovered=0, push=0, push_dup=0, errors=0, floodwaits=0, last_ok=None)
def msg_seen(src, mid): return mid in ST.get("msg_seen", {}).get(src, [])
def msg_mark(src, mid):
    L = ST.setdefault("msg_seen", {}).setdefault(src, [])
    if mid not in L: L.append(mid); ST["msg_seen"][src] = sorted(L)[-400:]; save_state(ST)
def msg_hi(src): return max(ST.get("msg_seen", {}).get(src, []) or [0])
async def ingest(lock, src, mid, text, tpost, media, via, reply_to=None):
    """The ONLY entry for new Telegram posts (push and poll). Returns True if it was new."""
    async with lock:
        if msg_seen(src, mid):
            if via == "push": PSTAT["push_dup"] += 1; jlog("copier.log.jsonl", dict(event="PUSH_AFTER_POLL", source=src, msg_id=mid, lag_s=round(time.time() - tpost, 2)))
            return False
        msg_mark(src, mid); lag = time.time() - tpost
        stale = via == "poll" and lag > POLL_MAX_AGE_SEC
        jlog("messages.jsonl", dict(source=src, msg_id=mid, posted_utc=now_iso(tpost), text=text, media=media, via=via, lag_s=round(lag, 2), **(dict(stale_not_handled=True) if stale else {})))
        if stale: return True
        if via == "push": PSTAT["push"] += 1
        else: PSTAT["recovered"] += 1; jlog("copier.log.jsonl", dict(event="POLL_RECOVERED", source=src, msg_id=mid, lag_s=round(lag, 2)))
        await handle_text(src, mid, text, tpost, reply_to=reply_to)
        return True
async def poll_loop(c, chats, lock):
    from telethon.errors import FloodWaitError
    backoff = 0.0
    await asyncio.sleep(2)
    last_hb = 0.0
    while True:
        try:
            for src, ent in chats.items():
                hi = msg_hi(src)
                ms = await c.get_messages(ent, limit=POLL_LIMIT, min_id=hi)
                PSTAT["polls"] += 1
                for m in sorted(ms, key=lambda x: x.id):
                    if m.date is None: continue
                    await ingest(lock, src, m.id, m.raw_text or "", m.date.timestamp(), type(m.media).__name__ if m.media else None, "poll", reply_to=reply_id(m))
                await asyncio.sleep(0.4)
            PSTAT["last_ok"] = now_iso(); backoff = 0.0
        except FloodWaitError as ex:
            PSTAT["floodwaits"] += 1; backoff = max(backoff * 2, ex.seconds + 1.0); jlog("copier.log.jsonl", dict(event="POLL_FLOODWAIT", seconds=ex.seconds, sleeping=backoff)); await asyncio.sleep(backoff); continue
        except Exception as ex:
            PSTAT["errors"] += 1; backoff = min(60.0, max(backoff * 2, POLL_SEC)); jlog("errors.jsonl", dict(where="poll", err=type(ex).__name__ + ":" + str(ex)[:200], backoff=backoff)); await asyncio.sleep(backoff); continue
        if time.time() - last_hb > 300: last_hb = time.time(); jlog("copier.log.jsonl", dict(event="POLL_HEARTBEAT", **PSTAT))
        await asyncio.sleep(POLL_SEC)

async def main():
    from telethon import TelegramClient, events
    c = TelegramClient("/opt/abutron-tg/david", int(os.environ["TELEGRAM_API_ID"]), os.environ["TELEGRAM_API_HASH"])
    await c.connect()
    if not await c.is_user_authorized(): raise SystemExit("TELEGRAM_SESSION_NOT_AUTHORIZED")
    chats = {}
    async for d in c.iter_dialogs():
        for k, fn in SOURCES.items():
            if k not in chats and fn(d.name or ""): chats[k] = d.entity
    async for d in c.iter_dialogs():   # eddi: match by username only (read-only dialog listing, same as above)
        un = (getattr(d.entity, "username", None) or "").lower()
        if "eddi" not in chats and un in EDDI_USERNAMES: chats["eddi"] = d.entity
        if "unitedkings" not in chats and un in UK_USERNAMES: chats["unitedkings"] = d.entity   # exact username: @unitedkings1 only
        if "rex" not in chats and (un in REX_USERNAMES or getattr(d.entity, "id", None) in REX_CHANNEL_IDS): chats["rex"] = d.entity   # exact id 3910633036 / @REXTradingSignall only
        if "chartanalysis" not in chats and (un in CA_USERNAMES or getattr(d.entity, "id", None) in CA_CHANNEL_IDS): chats["chartanalysis"] = d.entity   # ADD2
        if "puprime" not in chats and (un in PP_USERNAMES or getattr(d.entity, "id", None) in PP_CHANNEL_IDS): chats["puprime"] = d.entity   # ADD2
    ids = {(await c.get_peer_id(e)): k for k, e in chats.items()}
    meta = dict(sources=sorted(chats), started=now_iso(), source_modes=dict({k: "trade" for k in chats if k not in ("pat", "eddi", "unitedkings", "chartanalysis", "puprime")}, **({"chartanalysis": "trade" if CA_PLACE else "log_only"} if "chartanalysis" in chats else {}), **({"puprime": "trade" if PP_PLACE else "log_only"} if "puprime" in chats else {}), **({"unitedkings": "trade" if UK_PLACE else "log_only"} if "unitedkings" in chats else {}), **({"pat": "trade" if PAT_PLACE else "log_only"} if "pat" in chats else {}), **({"eddi": "trade" if EDDI_PLACE else "log_only"} if "eddi" in chats else {}), **({"rex": "trade" if REX_PLACE else "log_only"} if "rex" in chats else {})))
    for k in SRC_LOG_ONLY:
        if k in meta["source_modes"]: meta["source_modes"][k] = "log_only_dropped"
    jlog("copier.log.jsonl", dict(event="START", sources=sorted(chats), source_modes=meta["source_modes"], place_orders=PLACE_ORDERS, accounts=ACCOUNTS))
    lock = asyncio.Lock()
    @c.on(events.NewMessage(chats=list(chats.values())))
    async def on_msg(ev):
        src = ids.get(ev.chat_id, "unknown"); text = ev.raw_text or ""; tpost = ev.message.date.timestamp()
        await ingest(lock, src, ev.id, text, tpost, type(ev.message.media).__name__ if ev.message.media else None, "push", reply_to=reply_id(ev.message))
    @c.on(events.MessageEdited(chats=list(chats.values())))
    async def on_edit(ev):   # only used for "double lot" (a signal posted first and edited to add DOUBLE LOTSIZE); signals are never re-placed
        src = ids.get(ev.chat_id, "unknown"); text = ev.raw_text or ""
        if fam(src) != "fxtv" or not DBL_ENABLE: return
        jlog("messages.jsonl", dict(source=src, msg_id=ev.id, posted_utc=now_iso(ev.message.date.timestamp()), text=text, edit=True, via="push"))
        async with lock:
            await handle_text(src, ev.id, text, time.time(), edited=True)
    asyncio.get_event_loop().create_task(housekeeping(meta))
    for src, ent in chats.items():   # first run only: mark the newest posts as seen (never trade history); later restarts keep the persisted set
        if src not in ST.get("msg_seen", {}):
            try:
                for m in await c.get_messages(ent, limit=30): msg_mark(src, m.id)
                ST.setdefault("msg_seen", {}).setdefault(src, [])
            except Exception as ex: jlog("errors.jsonl", dict(where="poll_baseline", err=type(ex).__name__ + ":" + str(ex)[:200]))
    if PAT_CATCHUP_SEC > 0 and "pat" in chats:   # read-only: replay still-fresh PAT posts that arrived while the copier did not listen to PAT
        try:
            msgs = [m for m in await c.get_messages(chats["pat"], limit=25) if m.date and time.time() - m.date.timestamp() <= PAT_CATCHUP_SEC]
            for m in sorted(msgs, key=lambda x: x.id):
                async with lock:
                    msg_mark("pat", m.id); await handle_text("pat", m.id, m.raw_text or "", m.date.timestamp())
            jlog("copier.log.jsonl", dict(event="PAT_CATCHUP", considered=len(msgs), window_sec=PAT_CATCHUP_SEC))
        except Exception as ex: jlog("errors.jsonl", dict(where="pat_catchup", err=type(ex).__name__ + ":" + str(ex)[:200]))
    if POLL_SEC > 0:
        asyncio.get_event_loop().create_task(poll_loop(c, chats, lock)); jlog("copier.log.jsonl", dict(event="POLL_START", poll_sec=POLL_SEC, max_age_sec=POLL_MAX_AGE_SEC, chats=sorted(chats)))
    await c.run_until_disconnected()

if __name__ == "__main__":
    asyncio.run(main())
