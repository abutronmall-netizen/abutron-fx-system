"""Tests for the pullback/reversal BUY strategies (pullback_fvg.py, pullback_signals.py, shadow_bounce_buy.py). Offline, synthetic bars, nothing live is written."""
import json, os, re
import numpy as np
import pytest
import pullback_fvg as PF
import pullback_signals as PS
import shadow_bounce_buy as SB

UP = lambda tc: 1


def walk(n=30000, seed=7, vol=1.4, base=3000.0):
    rng = np.random.default_rng(seed)
    t = 1_700_000_100 - 1_700_000_100 % 300 + 300 * np.arange(n, dtype=np.int64)
    c = base + rng.normal(0, vol, n).cumsum()
    o = np.r_[c[0], c[:-1]]
    hi = np.maximum(o, c) + np.abs(rng.normal(0, vol / 2, n)); lo = np.minimum(o, c) - np.abs(rng.normal(0, vol / 2, n))
    return t, np.stack([o, hi, lo, c], 1)


def test_id_and_params():
    assert re.fullmatch(r"pullback_fvg_buy-[0-9a-f]{8}:XAUUSD", PF.B_ID)
    assert PF.B_PARAMS["side"] == "BUY" and PF.B_PARAMS["rr"] == 3.0 and PF.B_PARAMS["h4_trend"] is True


def test_sim_trade_sl_tp_sameBar_open_time():
    H = np.array([10.0, 10.5, 12.0, 11.0]); Lo = np.array([9.8, 9.9, 10.0, 9.0]); C = np.array([10, 10, 11, 10.0])
    # entry 10, stop 9.5, target 11.5: bar0 no hit, bar1 no hit, bar2 hits TP -> +3R minus cost
    r, k, out = PF.sim_trade(H, Lo, C, 0, 10.0, 9.5, 11.5, 100, 0.0)
    assert (out, k) == ("TP", 2) and r == pytest.approx(3.0)
    # bar 3 low 9.0 also under stop but TP came first
    H2 = H.copy(); Lo2 = Lo.copy(); Lo2[2] = 9.0       # same bar hits SL and TP -> SL
    r, k, out = PF.sim_trade(H2, Lo2, C, 0, 10.0, 9.5, 11.5, 100, 0.0)
    assert (out, k) == ("SL", 2) and r == pytest.approx(-1.0)
    r, k, out = PF.sim_trade(H, Lo, C, 0, 10.0, 9.5, 20.0, 100, 0.0)       # nothing hit before data ends... SL hit at bar3 (9.0)
    assert out == "SL" and k == 3
    assert PF.sim_trade(H[:3], np.full(3, 9.9), C[:3], 0, 10.0, 9.5, 20.0, 100, 0.0) is None     # still open
    assert PF.sim_trade(H[:3], np.full(3, 9.9), C[:3], 3, 10.0, 9.5, 20.0, 100, 0.0) is None     # entry bar not there yet
    r, k, out = PF.sim_trade(H[:3], np.full(3, 9.9), C[:3], 0, 10.0, 9.5, 20.0, 3, 0.0)           # max hold reached -> exit at close
    assert out == "TIME" and k == 2
    r, k, out = PF.sim_trade(H, Lo, C, 0, 10.0, 9.5, 11.5, 100, 0.1)      # cost in price units / stop distance
    assert r == pytest.approx((1.5 - 0.1) / 0.5)


def test_wait_fill_statuses():
    Lo = np.array([10.0, 10.0, 9.0, 8.0])
    assert PF.wait_fill(Lo, 4, 0, 9.5, 5, 7.0) == ("FILLED", 2)
    assert PF.wait_fill(Lo, 4, 0, 5.0, 5, 8.5) == ("STOPPED", None)         # stop touched first
    assert PF.wait_fill(Lo, 2, 0, 9.5, 5, 7.0) == ("PENDING", None)         # no closed bar after yet to decide
    assert PF.wait_fill(np.full(10, 10.0), 10, 0, 9.0, 3, 5.0) == ("EXPIRED", None)
    assert PF.wait_fill(Lo, 4, 0, 9.0, 5, 9.0) == ("FILLED", 2)             # limit and stop in the same bar -> filled bar (SL then decided in sim)


def test_bad_hour_window():
    day = 1_700_000_000 - 1_700_000_000 % 86400
    assert PF.bad_hour(day + 21 * 3600) and PF.bad_hour(day + 0.25 * 3600) and not PF.bad_hour(day + 10 * 3600) and not PF.bad_hour(day + 20 * 3600)


@pytest.fixture(scope="module")
def data(): return walk()


def _key(x): return (x["j0"], x["status"], round(x["e"], 6), round(x["L"], 6))


def test_scan_b_is_causal_and_makes_signals(data):
    t, b = data
    full = PF.scan_b(t, b, UP)
    assert len(full) >= 3, "synthetic walk should produce some setups"
    M = 20000
    part = PF.scan_b(t[:M], b[:M], UP)
    done = {_key(x) for x in full if x["status"] in ("FILLED", "STOPPED", "EXPIRED") and x["j0"] < M - 200}
    got = {_key(x) for x in part if x["j0"] < M - 200}
    assert done == got                   # signals older than ~16 h never change when more bars arrive (no look-ahead)
    for x in full:
        assert x["L"] < x["e"] < x["T"] and x["T"] - x["e"] == pytest.approx(3.0 * (x["e"] - x["L"]))
        if x["status"] == "FILLED": assert x["k0"] > x["j0"] and x["k0"] <= x["j0"] + PF.WAIT


def test_scan_b_h4_filter_only_removes(data):
    t, b = data
    up = PF.scan_b(t, b, UP); dn = PF.scan_b(t, b, lambda tc: -1); nof = PF.scan_b(t, b, lambda tc: -1, require_h4=False)
    assert dn == [] and len(nof) >= len(up) > 0


def test_scan_b_open_trade_blocks_next_signal(data):
    t, b = data
    r = PF.scan_b(t, b, UP)
    prev = None
    for x in sorted((y for y in r if y["status"] == "FILLED"), key=lambda y: y["j0"]):
        if prev is not None: assert x["j0"] > (prev["kx"] if prev["kx"] is not None else 10 ** 12)
        prev = x


def test_scan_a_causal_and_variants(data):
    t, b = data
    a3 = PF.scan_a(t, b, "3R"); ar = PF.scan_a(t, b, "rng")
    assert len(a3) >= 3 and len(ar) >= 3
    M = 20000
    part = PF.scan_a(t[:M], b[:M], "3R")
    f = {(x["j0"], round(x["e"], 6)) for x in a3 if x["j0"] < M - 3000 }
    p = {(x["j0"], round(x["e"], 6)) for x in part if x["j0"] < M - 3000}
    assert f == p
    for x in a3:
        assert x["k0"] == x["j0"] + 1 and x["L"] < x["e"] and x["T"] == pytest.approx(x["e"] + 3 * (x["e"] - x["L"]))
    for x in ar:
        assert x["T"] >= x["e"] + 1.5 * (x["e"] - x["L"]) - 1e-9


def test_build_plan_runner_contract():
    sig = dict(e=3650.0, L=3640.0, T=3680.0, tc=1_800_000_000, expires_t=1_800_000_000 + 7200, sig_close=3655.0)
    sid = PF.B_ID
    plan, why = PS.build_plan(sig, 3656.0, 1_800_000_030, sid, 0.3)
    assert why is None
    assert plan["source"] == "research_cycle:" + sid and plan["strategy_id"] == sid and plan["direction"] == "BUY"
    assert plan["stop"] < plan["entry"] < plan["target"] and plan["rc_limit"] == plan["entry"] and plan["rc_limit_expires_t"] == sig["expires_t"]
    z = plan["entry_zone"]; assert min(z.values()) == plan["stop"] and max(z.values()) == plan["entry"]
    assert plan["r_multiple"] == 3.0 and plan["stop_distance"] == pytest.approx(10.0) and plan["episode_id"].startswith("rc:pullback:")
    assert PS.build_plan(sig, 3656.0, sig["expires_t"] + 1, sid)[1] == "PULLBACK_EXPIRED_UNFILLED"
    assert PS.build_plan(sig, 3639.0, 1_800_000_030, sid)[1] == "PRICE_AT_OR_BELOW_STOP"
    assert PS.build_plan(dict(sig, L=3649.8), 3656.0, 1_800_000_030, sid)[1] == "COST_TOO_HIGH_FOR_STOP"


def test_writer_flag_off_publishes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("RC_PULLBACK_FVG", "0"); monkeypatch.setenv("RC_PULLBACK_FORCE", "1")
    monkeypatch.setattr(PS, "OUT", str(tmp_path / "plans.json")); monkeypatch.setattr(PS, "LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(PS.LS, "snapshot", lambda: (_ for _ in ()).throw(RuntimeError("no feed in tests")))
    assert PS.main() == 0
    d = json.load(open(tmp_path / "plans.json"))
    assert d["strategies_in_demo"] == 0 and d["flag_RC_PULLBACK_FVG"] == "off" and d["brokers"][0]["symbols"] == [] and d["orders_sent"] == 0 and d["execution_enabled"] is False


def test_writer_flag_on_without_feed_is_clean(tmp_path, monkeypatch):
    monkeypatch.setenv("RC_PULLBACK_FVG", "1"); monkeypatch.setenv("RC_PULLBACK_FORCE", "1")
    monkeypatch.setattr(PS, "OUT", str(tmp_path / "plans.json")); monkeypatch.setattr(PS, "LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(PS.LS, "snapshot", lambda: (_ for _ in ()).throw(RuntimeError("no feed in tests")))
    assert PS.main() == 0
    d = json.load(open(tmp_path / "plans.json")); assert d["brokers"][0]["status"] == "NO_DATA" and d["brokers"][0]["diagnostics"][PF.B_ID] == "NO_SNAPSHOT"


def test_shadow_records_dedupe_and_log_only(data, tmp_path, monkeypatch):
    t, b = data
    tr = PF.scan_a(t, b, "3R"); now = float(t[-1] + 400)
    recs = SB.records(tr, t, now, set(), set(), "3R")
    assert recs and all(r["orders"] == 0 and r["shadow"] is True and r["direction"] == "BUY" for r in recs if r["type"] == "signal")
    ss = {r["key"] for r in recs if r["type"] == "signal"}; oo = {r["key"] for r in recs if r["type"] == "outcome"}
    assert SB.records(tr, t, now, ss, oo, "3R") == []                   # second run adds nothing
    p = tmp_path / "shadow.jsonl"
    monkeypatch.setattr(SB, "OUT", str(p)); monkeypatch.setattr(SB.LS, "snapshot", lambda: None)
    monkeypatch.setattr(SB.LS, "m5_series", lambda sym, snap, n: (t[-9000:], b[-9000:]))
    monkeypatch.setattr(SB.time, "time", lambda: float(t[-1] + 400))
    assert SB.main() == 0 and p.exists()
    n1 = sum(1 for _ in open(p)); assert n1 > 0
    assert SB.main() == 0 and sum(1 for _ in open(p)) == n1               # idempotent
    for line in open(p):
        j = json.loads(line); assert j["type"] in ("signal", "outcome") and j["orders"] == 0 and j["shadow"] is True
    monkeypatch.setenv("RC_SHADOW_BOUNCE", "0"); p.unlink()
    assert SB.main() == 0 and not p.exists()


def test_shadow_is_on_no_allow_list_and_has_no_plan_path():
    assert not any(v.startswith(("pullback", "bounce_buy-")) for v in ("bounce_buy_A_3R", "bounce_buy_A_rng"))
    src = open(SB.__file__).read()
    assert "strategy-plans" not in src.replace("publishes NO plan file", "") and "ALLOW" not in src.replace("on NO allow-list", "")
    for f in ("/etc/abutron/rc-lineup-9839.env", "/etc/abutron/rc-lineup-9310.env", "/etc/abutron/rc-lineup-jm.env"):
        if os.path.exists(f): assert "bounce_buy_A_" not in open(f).read()
