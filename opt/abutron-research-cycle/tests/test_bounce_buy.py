"""Tests for strategy A as a real strategy (bounce_signals.py, family bounce_buy). Offline, nothing live is written."""
import json, re
import numpy as np
import pytest
import pullback_fvg as PF
import bounce_signals as BS
import test_pullback_fvg as TP


def test_ids_distinct_and_well_formed():
    assert re.fullmatch(r"bounce_buy-[0-9a-f]{8}:XAUUSD", PF.A_ID)
    assert PF.A_ID != PF.B_ID and PF.A_FAMILY != PF.B_FAMILY
    assert PF.A_PARAMS["h4_trend"] is False and PF.A_PARAMS["entry"] == "market" and PF.A_PARAMS["target"] == "range_top_24h" and PF.A_PARAMS["side"] == "BUY"
    assert not PF.A_ID.startswith("bounce_buy_A_")           # shadow ids are separate and never on an allow-list


def _sig(**k):
    s = dict(e=3653.0, L=3641.0, T=3830.0, tc=1_800_000_000, outcome=None, sweep_low=3641.5, range_top=3830.0)
    s.update(k); return s


def test_build_plan_runner_contract():
    now = 1_800_000_040
    plan, why = BS.build_plan(_sig(), 3653.4, now, PF.A_ID, 0.2)
    assert why is None
    assert plan["source"] == "research_cycle:" + PF.A_ID and plan["strategy_id"] == PF.A_ID and plan["direction"] == "BUY"
    assert plan["stop"] < plan["entry"] < plan["target"] and plan["stop"] == 3641.0 and plan["target"] == 3830.0
    assert "rc_limit" not in plan                           # market entry: the runner does not wait for a pullback
    z = plan["entry_zone"]; assert max(z.values()) == plan["entry"] and min(z.values()) < plan["entry"]
    assert plan["r_multiple"] == pytest.approx((3830.0 - 3653.4) / (3653.4 - 3641.0), abs=1e-3) and plan["episode_id"].startswith("rc:bounce:")


def test_build_plan_skips():
    now = 1_800_000_040
    assert BS.build_plan(_sig(), 3653.0, 1_800_000_000 + 901, PF.A_ID)[1].startswith("SIGNAL_AGE")
    assert BS.build_plan(_sig(), 3653.0, 1_799_999_000, PF.A_ID)[1].startswith("SIGNAL_AGE")
    assert BS.build_plan(_sig(outcome="SL"), 3653.0, now, PF.A_ID)[1] == "SIGNAL_ALREADY_RESOLVED_SL"
    assert BS.build_plan(_sig(), 3640.0, now, PF.A_ID)[1] == "PRICE_AT_OR_BELOW_STOP"
    assert BS.build_plan(_sig(), 3665.5, now, PF.A_ID)[1].startswith("PRICE_MOVED")       # > 0.5 x 12 pts from the signal close
    assert BS.build_plan(_sig(T=3660.0), 3653.0, now, PF.A_ID)[1] == "TARGET_TOO_CLOSE"
    assert BS.build_plan(_sig(L=3652.8), 3653.0, now, PF.A_ID)[1] == "COST_TOO_HIGH_FOR_STOP"


def _run(tmp_path, monkeypatch, flag):
    monkeypatch.setenv("RC_BOUNCE_BUY", flag); monkeypatch.setenv("RC_BOUNCE_FORCE", "1")
    monkeypatch.setattr(BS, "OUT", str(tmp_path / "plans.json")); monkeypatch.setattr(BS, "LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(BS.LS, "snapshot", lambda: (_ for _ in ()).throw(RuntimeError("no feed in tests")))
    assert BS.main() == 0
    return json.load(open(tmp_path / "plans.json"))


def test_writer_flag_off_publishes_nothing(tmp_path, monkeypatch):
    d = _run(tmp_path, monkeypatch, "0")
    assert d["strategies_in_demo"] == 0 and d["flag_RC_BOUNCE_BUY"] == "off" and d["brokers"][0]["symbols"] == [] and d["orders_sent"] == 0 and d["execution_enabled"] is False


def test_writer_flag_on_without_feed_is_clean(tmp_path, monkeypatch):
    d = _run(tmp_path, monkeypatch, "1")
    assert d["flag_RC_BOUNCE_BUY"] == "on" and d["brokers"][0]["diagnostics"][PF.A_ID] == "NO_SNAPSHOT"


def test_writer_publishes_fresh_signal_from_bars(tmp_path, monkeypatch):
    t, b = TP.walk()
    sigs = PF.scan_a(t, b, "rng")
    s = next(x for x in sigs if x["j0"] >= 1500)
    now = float(s["tc"] + 60)
    cut = int(np.searchsorted(t, s["tc"]))                  # bars known at that moment
    class Q: ask = float(s["e"]); bid = float(s["e"]) - 0.2
    class Snap: quotes = {"XAUUSD": Q()}
    monkeypatch.setenv("RC_BOUNCE_BUY", "1"); monkeypatch.setenv("RC_BOUNCE_FORCE", "1")
    monkeypatch.setattr(BS, "OUT", str(tmp_path / "plans.json")); monkeypatch.setattr(BS, "LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(BS.LS, "snapshot", lambda: Snap()); monkeypatch.setattr(BS.LS, "m5_series", lambda sym, snap, n: (t[:cut], b[:cut]))
    monkeypatch.setattr(BS.time, "time", lambda: now)
    monkeypatch.setattr(BS.E, "cost_price", lambda *a, **k: 0.2)
    BS.main()
    d = json.load(open(tmp_path / "plans.json")); dg = d["brokers"][0]["diagnostics"][PF.A_ID]
    assert dg == "PLAN" or dg.startswith(("TARGET_TOO_CLOSE", "COST_TOO_HIGH", "PRICE_")), dg
    if dg == "PLAN":
        p = d["brokers"][0]["symbols"][0]["plan"]; assert p["stop"] == pytest.approx(s["L"], abs=1e-3) and p["target"] == pytest.approx(s["T"], abs=1e-3)
        assert len(open(tmp_path / "ledger.jsonl").readlines()) == 1
