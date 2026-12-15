"""LOG-ONLY dry test of the upgrade logic against the live DEMO account files. Places nothing, writes no copier state (only news_calendar.json)."""
import os, sys, json, time, importlib.util, datetime as dt
os.environ.update(PLACE_ORDERS="0", RISK_LOT="1", RISK_PCT=sys.argv[1], EXPOSURE_CAP="1", EXPOSURE_CAP_PCT=sys.argv[2], NEWS_FILTER="1", UPGRADES_LOG_ONLY="0")
spec = importlib.util.spec_from_file_location("cn", "/opt/abutron-tg/copier.next.py"); cn = importlib.util.module_from_spec(spec); spec.loader.exec_module(cn)
cn.save_state = lambda st: None
print("flags", dict(risk=cn.RISK_LOT, risk_pct=cn.RISK_PCT, cap=cn.EXPO_CAP, cap_pct=cn.EXPO_CAP_PCT, news=cn.NEWS_ON, place=cn.PLACE_ORDERS))
try: print("news_fetch usd events:", cn.news_fetch())
except Exception as ex: print("news_fetch ERR", type(ex).__name__, str(ex)[:120])
for e in sorted(cn.news_events(), key=lambda e: e["t"]):
    if e["t"] > time.time() - 3600: print("  event", e["title"], dt.datetime.fromtimestamp(e["t"], dt.timezone.utc).strftime("%a %d %b %H:%M UTC"), e.get("src"))
print("news_block now:", cn.news_block())
t = dt.datetime(2026, 12, 9, 19, 5, tzinfo=dt.timezone.utc).timestamp(); print("news_block Wed 9 Dec 19:05 UTC:", (cn.news_block(t) or {}).get("title"))
t = dt.datetime(2026, 12, 10, 13, 50, tzinfo=dt.timezone.utc).timestamp(); print("news_block Thu 10 Dec 13:50 UTC:", (cn.news_block(t) or {}).get("title"))
TESTS = [("PAT 10451-like SELL zone 3778.5 SL 3787, 6 TPs", "SELL", 8.5, 6), ("FXTV 23099-like SELL SL $19, 3 TPs", "SELL", 19.0, 3), ("FXTV BUY SL $20, 3 TPs", "BUY", 20.0, 3), ("FXTV BUY SL $20, double lot (6 orders, 3 TPs)", "BUY", 20.0, 3, 6)]
for acct in cn.ACCOUNTS:
    try:
        a = cn.read_acct(acct); vp = cn.read_vp(acct); sp = a["spec"]["XAUUSD"]
        print("\\nACCT", acct, cn.KIND[acct], "equity", round(a["equity"], 2), "positions", len(vp["positions"]), "orders", len(vp["orders"]),
              "exposure buy/sell", cn.open_risk(acct, vp, "XAUUSD", "BUY", a["equity"])[0], cn.open_risk(acct, vp, "XAUUSD", "SELL", a["equity"])[0], "cap", round(cn.EXPO_CAP_PCT * a["equity"], 2))
        for tt in TESTS:
            name, side, dist, ntp = tt[:4]; nlegs = tt[4] if len(tt) > 4 else ntp
            ent = sp["bid"] if side == "SELL" else sp["ask"]; sl = ent + dist if side == "SELL" else ent - dist
            lot, nl, info = cn.calc_lot(acct, a, vp, "XAUUSD", nlegs, side=side, ent=ent, sl=sl, ntp=ntp)
            keep = {k: info.get(k) for k in ("legacy_lot", "risk_lot", "expo_open", "expo_allow", "expo_need", "expo_lot", "expo_legs", "scaled_lot", "decision")}
            print("  ", name, "->", "lot", lot, "legs", nl, "| full-SL loss $", round((lot or 0) * nl * dist * 100, 2), "|", {k: v for k, v in keep.items() if v is not None})
    except Exception as ex: print("ACCT", acct, "ERR", type(ex).__name__, str(ex)[:150])
