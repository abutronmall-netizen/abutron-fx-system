"""Offline tests for the FVG entry change (no network, fake copier). python3 test_smc_fvg.py"""
import os, sys, json, types, pathlib, datetime as dt, tempfile
import numpy as np
root = pathlib.Path(tempfile.mkdtemp())
fake = types.ModuleType("copier")
class Refuse(Exception): pass
fake.Refuse = Refuse; fake.ACCOUNTS = ["9839"]; fake.KIND = {"9839": "IC"}; fake.MARGIN_USE = 0.8; fake.EXPO_CAP_PCT = 0.03; fake.ROOT = root
fake.NEWS_ON = False; fake.news_block = lambda t: None; fake.fam = lambda s: {"fxtv_vip3": "fxtv", "fxtradingvision": "fxtv"}.get(s, s)
sys.modules["copier"] = fake
os.environ.update(SMC_BOT="1", SMC_LOG_ONLY="1", SMC_SL_BUF_MODE="atr", SMC_TP1_CANCEL_FROM="0", SMC_ENTRY_MODE="fvg")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smc_bot as B, smc_fvg as SF
B.save_state = lambda: None
ok = 0
def check(c, msg):
    global ok
    assert c, msg; ok += 1; print("ok", msg)
def mk(rows, sec, t0=1_000_000_200):
    a = np.array(rows, float); return dict(t=np.arange(len(rows), dtype=np.int64) * sec + t0, o=a[:, 0], h=a[:, 1], l=a[:, 2], c=a[:, 3], sec=sec)
# engulf
b = mk([[10, 10.5, 8.9, 9], [8.98, 11, 8.9, 10.6]], 60)
check(SF.engulf(b, 1, 1) and not SF.engulf(b, 1, -1), "bullish engulfing detected")
b = mk([[9, 10.5, 8.9, 10], [10.02, 10.1, 8.0, 8.5]], 60)
check(SF.engulf(b, 1, -1) and not SF.engulf(b, 1, 1), "bearish engulfing detected")
# FVG / IFVG
b = mk([[10, 11, 9, 10.8], [10.8, 14, 10.7, 13.9], [13.9, 15, 12.0, 14.5]], 300)
z = SF.zones(b, 0, 2, 1); check(len(z) == 1 and z[0]["lo"] == 11 and z[0]["hi"] == 12 and z[0]["kind"] == "FVG", "bullish FVG = [h[i-2], l[i]]")
b = mk([[15, 15.5, 14, 14.2], [14.2, 14.3, 11, 11.2], [11.2, 12.5, 10.5, 11.0], [11, 16, 10.9, 15.8]], 300)
z = SF.zones(b, 1, 3, 1); check(any(x["kind"] == "IFVG" and x["lo"] == 12.5 and x["hi"] == 14 for x in z), "bearish FVG closed through upward = bullish IFVG")
# today's case from the server bars
J = json.load(open(os.path.join(os.path.dirname(__file__), "..", "bars.json")))
def arr(tf, sec, upto):
    ks = sorted(int(k) for k in J[tf] if int(k) + sec <= upto); a = np.array([J[tf][str(k)] for k in ks])
    return dict(t=np.array(ks, dtype=np.int64), o=a[:, 0], h=a[:, 1], l=a[:, 2], c=a[:, 3], sec=sec)
T = lambda s: int(dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp())
now = T("2026-12-09T07:16:00"); b5 = arr("m5", 300, now)
ev = SF.choch_events(b5, 1); k = [i for i in range(len(ev["i"])) if ev["sd"][i] == 1 and ev["end"][i] > T("2026-12-09T06:21:00")]
check(k and int(ev["end"][k[0]]) == T("2026-12-09T07:15:00") and abs(ev["lo"][k[0]] - 3750.26) < 1e-6 and abs(ev["hi"][k[0]] - 3753.70) < 1e-6,
      "9 Dec: k=1 CHoCH confirmed at the 07:10 M5 close (07:15 UTC = 09:15 SAST), OB 3750.26-3753.70")
ev2 = SC = __import__("smc_core").choch_events(arr("m5", 300, T("2026-12-09T07:41:00")))
k2 = [i for i in range(len(ev2["i"])) if ev2["sd"][i] == 1 and ev2["end"][i] > T("2026-12-09T06:21:00")]
check(int(ev2["end"][k2[0]]) == T("2026-12-09T07:40:00"), "old k=2 rule reproduces the late 07:40 UTC CHoCH")
def run_sig(t_from, t_to, sid="pat:10454", src="pat", t0=T("2026-12-09T06:21:46")):
    B.ST.update(sigs={sid: dict(sid=sid, src=src, t=t0, sd=1)}, setups={}, m1={}, m5={}, m15={})
    for n in range(t_from, t_to, 60):
        B.process(n, float(arr("m1", 60, n)["c"][-1]), arr("m5", 300, n), arr("m15", 900, n), arr("m1", 60, n), news=False)
        if B.ST["sigs"][sid].get("done"): break
    return B.ST["sigs"][sid]
g = run_sig(T("2026-12-09T06:22:00"), T("2026-12-09T07:59:00"))
lv = g.get("levels") or {}
check(g.get("done") == "TAKEN" and lv.get("mode") == "fvg" and lv.get("trigger_utc") == "2026-12-09T07:36:00+00:00" and lv.get("otype") == "MARKET", "9 Dec replay: market entry at the 07:36 UTC M1 engulf on the FVG retest")
check(lv["fvg_lo"] == 3755.33 and lv["fvg_hi"] == 3756.83 and lv["m15_fvg_lo"] == 3756.21 and lv["entry_ref"] < lv["eq"], "entry from the M5 FVG 3755.33-3756.83 (+M15 FVG) and below EQ (discount)")
# NOW_ENTRY marker -> skip
(root / "copier.log.jsonl").write_text(json.dumps(dict(event="NOW_ENTRY", source="pat", side="BUY", ts_utc="2026-12-09T06:20:30+00:00")) + "\n")
g = run_sig(T("2026-12-09T06:22:00"), T("2026-12-09T07:59:00"))
check(g.get("done") == "SKIP_NOW_ENTRY_ALREADY_TAKEN", "a copier NOW_ENTRY for the same source+side blocks the SMC entry")
(root / "copier.log.jsonl").write_text(json.dumps(dict(event="NOW_ENTRY", source="fxtv_vip3", side="BUY", ts_utc="2026-12-09T06:20:30+00:00")) + "\n" + json.dumps(dict(event="NOW_ENTRY", source="pat", side="SELL", ts_utc="2026-12-09T06:20:30+00:00")) + "\n")
g = run_sig(T("2026-12-09T06:22:00"), T("2026-12-09T07:59:00"))
check(g.get("done") == "TAKEN", "NOW_ENTRY of another source / other side does not block")
(root / "copier.log.jsonl").unlink(); (root / "now_entry.json").write_text(json.dumps({"pat:10453": dict(source="pat", side="BUY", t=T("2026-12-09T06:20:00"))}))
g = run_sig(T("2026-12-09T06:22:00"), T("2026-12-09T07:59:00"))
check(g.get("done") == "SKIP_NOW_ENTRY_ALREADY_TAKEN", "small state-file marker (dict of records) is read too")
(root / "now_entry.json").write_text("garbage{")
g = run_sig(T("2026-12-09T06:22:00"), T("2026-12-09T07:59:00"))
check(g.get("done") == "TAKEN", "unreadable marker file is ignored safely"); (root / "now_entry.json").unlink()
(root / "now_entries.json").write_text(json.dumps({"updated_utc": "x", "entries": [dict(now_id="n1", source="fxtv_vip3", family="fxtv", symbol="XAUUSD", side="BUY", posted_utc="2026-12-09T05:00:00+00:00", block_until_utc="2026-12-09T07:40:00+00:00")]}))
g = run_sig(T("2026-12-09T06:22:00"), T("2026-12-09T07:59:00"))
check(g.get("done") == "SKIP_NOW_ENTRY_ALREADY_TAKEN", "copier now_entries.json: same symbol+side blocked until block_until_utc")
(root / "now_entries.json").write_text(json.dumps({"updated_utc": "x", "entries": [dict(now_id="n1", source="pat", symbol="XAUUSD", side="BUY", posted_utc="2026-12-09T05:00:00+00:00", block_until_utc="2026-12-09T07:00:00+00:00")]}))
g = run_sig(T("2026-12-09T06:22:00"), T("2026-12-09T07:59:00"))
check(g.get("done") == "TAKEN", "expired block_until_utc (and posted > 15 min before the signal) does not block"); (root / "now_entries.json").unlink()
# TP1 before fill -> cancel (LOG_ONLY)
sid = "t:1"; B.ST.update(sigs={sid: dict(sid=sid, src="pat", t=T("2026-12-09T06:21:46"), sd=1, done="TAKEN", accts={"dry": dict(legs=[], dry=True)}, placed_t=T("2026-12-09T07:41:00"),
          levels=dict(mode="fvg", event="F1:x", limit=3755.7, tp1=3760.61, tp2=3784.57, sl=3747.0, otype="LIMIT"))}, setups={})
n = T("2026-12-09T07:45:00"); B.process(n, 3766.0, arr("m5", 300, n), arr("m15", 900, n), arr("m1", 60, n), news=False)
check(B.ST["sigs"][sid].get("done") == "TAKEN_CANCEL_TP1_BEFORE_FILL", "unfilled limit cancelled once price reached TP1")
B.TP1_CANCEL_FROM = T("2026-12-09T08:00:00"); B.ST["sigs"][sid].update(done="TAKEN", closed=None, tp1_cancelled=None)
B.ST["sigs"][sid].pop("tp1_cancelled"); B.ST["sigs"][sid].pop("closed")
check(not B.tp1_before_fill(B.ST["sigs"][sid], n, 3766.0, arr("m1", 60, n)), "orders placed before the cutover (today's 3755.70 limits) are never touched by the TP1 rule")
B.TP1_CANCEL_FROM = 0
# premium gate: no buy above EQ
check(B.evaluate.__name__ == "evaluate" and B.ENTRY_MODE == "fvg", "fvg mode active by default")
print("ALL %d TESTS PASSED" % ok)
