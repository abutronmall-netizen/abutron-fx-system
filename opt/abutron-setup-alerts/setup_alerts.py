#!/usr/bin/env python3
"""ABUTRON setup alerts (David Walker, approved 10 Dec 2026 15:03 SAST). LOG-ONLY ALERT SERVICE: it places NO orders, sends nothing,
touches no account/copier/terminal/switch. It only READS the IC terminals' closed-bar export (ABXIC_TRADE_BARS_V1.txt, the same feed
abutron-smc-bot uses) and the copier's news calendar, and WRITES /var/lib/abutron-setup-alerts/{alerts.jsonl,status.json,state.json,bars.json}.
Rules: detector.py (David's checklist). One alert per M5 CHoCH setup (dedupe on setup_id)."""
import glob, json, os, sys, time, datetime as dt, traceback
from pathlib import Path
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detector as D

ROOT = Path(os.environ.get("SA_ROOT", "/var/lib/abutron-setup-alerts")); ROOT.mkdir(parents=True, exist_ok=True)
BARS_GLOB = "/var/lib/private/abutron-client-mt5-*/terminal/MQL5/Files/ABXIC_TRADE_BARS_V1.txt"
NEWS_P = Path("/var/lib/abutron-tg/news_calendar.json")
LOOP = 15; SYM = "XAUUSD"; SEC = {"M5": 300, "M15": 900, "H1": 3600}; KEEP = {"M5": 7 * 86400, "M15": 14 * 86400, "H1": 40 * 86400}
CATCHUP = 900   # alerts whose confirming candle closed within the last 15 min are still emitted (restart safety); dedupe prevents repeats

def iso(t): return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat(timespec="seconds")
def jload(p, d):
    try: return json.loads(Path(p).read_text())
    except Exception: return d
def jsave(p, obj):
    tmp = Path(str(p) + ".tmp"); tmp.write_text(json.dumps(obj, default=str)); os.replace(tmp, p)

def read_bars(p):
    ln = Path(p).read_text(errors="replace").replace("\r", "").split("\n")
    while ln and ln[-1] == "": ln.pop()
    if len(ln) < 6 or ln[0] != "ABXIC_TRADE_BARS_V1" or not ln[-1].startswith("END\t"): raise ValueError("header")
    if int(ln[-1].split("\t")[1]) != len(ln) - 5: raise ValueError("count")
    t_exp = int(ln[2]); off = int(ln[3])
    if not -5 <= time.time() - t_exp <= 180: raise ValueError("stale:%d" % (time.time() - t_exp))
    out = {k: {} for k in SEC}
    for r in ln[4:-1]:
        x = r.split("\t")
        if len(x) < 8 or x[0] != "BAR" or x[1] != SYM or x[2] not in out: continue
        tu = int(x[3]) - off
        if tu + SEC[x[2]] <= t_exp: out[x[2]][str(tu)] = [float(x[4]), float(x[5]), float(x[6]), float(x[7])]
    return t_exp, out

def refresh(cache):
    errs = []
    for i, p in enumerate(sorted(glob.glob(BARS_GLOB))):
        try:
            t_exp, out = read_bars(p)
            if not out["M5"]: raise ValueError("no_xau_m5")
            for tf, d in out.items():
                c = cache.setdefault(tf, {}); c.update(d)
                for k in [k for k in c if int(k) < time.time() - KEEP[tf]]: del c[k]
            return "ic_feed_%d" % i, t_exp
        except Exception as ex: errs.append("feed_%d:%s" % (i, str(ex)[:60]))
    raise RuntimeError("NO_FEED " + ";".join(errs))

def arr(cache, tf, now):
    sec = SEC[tf]; d = cache.get(tf, {}); ks = sorted(int(k) for k in d if int(k) + sec <= now)
    a = np.array([d[str(k)] for k in ks], float) if ks else np.zeros((0, 4))
    return dict(t=np.array(ks, dtype=np.int64), o=a[:, 0], h=a[:, 1], l=a[:, 2], c=a[:, 3], sec=sec)

def news_near(t, pad=1800):
    ev = jload(NEWS_P, {}).get("events", [])
    hit = [e for e in ev if e.get("t") is not None and abs(float(e["t"]) - t) <= pad]
    return [dict(title=e.get("title"), t_utc=iso(float(e["t"]))) for e in hit][:3]

def to_line(a):
    side = a["side"]; z = a["zones"]
    reason = ("M5 %s CHoCH %s, OB %.2f-%.2f retested %s, M5 %s %.2f-%.2f + M15 %s %.2f-%.2f, M5 engulfing close %.2f, "
              "%s of M15 (%s%%) and H1 (%s%%); SL %.2f beyond OB, TP %.2f (%s), R:R %.2f") % (
        "bullish" if side == "BUY" else "bearish", iso(a["choch_t"])[11:16] + "Z", a["entry_zone"]["ob_lo"], a["entry_zone"]["ob_hi"], iso(a["retest_t"])[11:16] + "Z",
        a["fvg_m5"]["kind"], a["fvg_m5"]["lo"], a["fvg_m5"]["hi"], a["fvg_m15"]["kind"], a["fvg_m15"]["lo"], a["fvg_m15"]["hi"], a["entry_zone"]["ref_entry"],
        z["M15"]["zone"], z["M15"]["pos_pct"], z["H1"]["pos_pct"], a["sl"], a["tp"], a["tp_src"], a["rr"])
    return dict(ts_utc=iso(time.time()), kind="SETUP_ALERT", log_only=True, symbol=SYM, setup_id=a["setup_id"], side=side,
                entry_zone=a["entry_zone"], sl=a["sl"], tp=a["tp"], tp_src=a["tp_src"], risk_pts=a["risk"], rr=a["rr"],
                checklist={"1_m5_choch": True, "2_ob_retest": True, "3_fvg_ifvg_m5": True, "3_fvg_ifvg_m15": True, "4_m5_engulfing": True,
                           "5_zone_m15_" + ("discount" if side == "BUY" else "premium"): True, "5_zone_h1_" + ("discount" if side == "BUY" else "premium"): True,
                           "6_rr_ge_%.1f" % D.MIN_RR: True},
                fvg_m5=a["fvg_m5"], fvg_m15=a["fvg_m15"], zones=z, h1_trend=a["h1_trend"],
                times_utc=dict(choch=iso(a["choch_t"]), retest=iso(a["retest_t"]), confirm=iso(a["conf_t"])),
                news_within_30m=news_near(a["conf_t"]), reason=reason)

def main(once=False):
    st = jload(ROOT / "state.json", {}); cache = jload(ROOT / "bars.json", {})
    if not st.get("started_t"): st["started_t"] = int(time.time())
    st.setdefault("seen", []); last5 = None; err = None; feed = None; t_feed = 0; P = None
    while True:
        now = int(time.time())
        try:
            feed, t_feed = refresh(cache); err = None
            b5, b15, bh = arr(cache, "M5", t_feed), arr(cache, "M15", t_feed), arr(cache, "H1", t_feed)
            k5 = int(b5["t"][-1]) if len(b5["t"]) else 0
            if k5 != last5 and len(b5["t"]) > 100 and len(b15["t"]) > 30 and len(bh["t"]) > 20:
                last5 = k5; P = D.Pre(b5, b15, bh)
                frm = max(st["started_t"], now - CATCHUP)
                alerts, _ = D.scan(P, frm)
                with open(ROOT / "alerts.jsonl", "a") as fh:
                    for a in alerts:
                        if a["setup_id"] in st["seen"]: continue
                        fh.write(json.dumps(to_line(a)) + "\n"); st["seen"] = (st["seen"] + [a["setup_id"]])[-500:]
                        st["last_alert"] = dict(setup_id=a["setup_id"], side=a["side"], conf_utc=iso(a["conf_t"]))
                        st.setdefault("count", {})[iso(a["conf_t"])[:10]] = st.setdefault("count", {}).get(iso(a["conf_t"])[:10], 0) + 1
                jsave(ROOT / "bars.json", cache); jsave(ROOT / "state.json", st)
        except Exception as ex:
            err = "%s:%s" % (type(ex).__name__, str(ex)[:200])
        s = dict(ts_utc=iso(time.time()), heartbeat=int(time.time()), service="abutron-setup-alerts", log_only=True, orders_placed=0,
                 feed=feed, feed_export_utc=iso(t_feed) if t_feed else None, feed_age_s=(now - t_feed) if t_feed else None,
                 last_m5_bar_utc=iso(last5) if last5 else None, bars={k: len(v) for k, v in cache.items()},
                 m5_trend={1: "UP", -1: "DOWN"}.get(int(P.tr[-1]), "NONE") if P is not None and len(P.tr) else None,
                 alerts_today=st.get("count", {}).get(iso(now)[:10], 0), last_alert=st.get("last_alert"), started_utc=iso(st["started_t"]), error=err,
                 rules=dict(near_touch=D.NEAR, setup_life_m5_bars=D.LIFE, retest_to_engulf_bars=D.RETEST_BARS, zone_mode=D.ZONE_MODE, min_rr=D.MIN_RR))
        jsave(ROOT / "status.json", s)
        if once: print(json.dumps(s, indent=1)); return
        time.sleep(LOOP)

if __name__ == "__main__":
    main(once="--once" in sys.argv)
