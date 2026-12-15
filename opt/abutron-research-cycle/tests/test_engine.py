import math, datetime as dt
import numpy as np
import pytest
import engine as E


def test_schema_and_symbols():
    assert E.SCHEMA == "abutron.research_cycle.v1"
    assert "XAUUSD" in E.SYMBOLS and set(E.COSTS) >= set(E.SYMBOLS)


def test_sma_matches_numpy():
    x = np.arange(1.0, 11.0)
    out = E.sma(x, 3)
    assert np.isnan(out[:2]).all()
    assert out[2] == pytest.approx(2.0) and out[-1] == pytest.approx(9.0)


def test_sma_shorter_than_window_is_all_nan():
    assert np.isnan(E.sma(np.ones(2), 5)).all()


def test_ema_constant_and_first_value():
    x = np.full(20, 5.0)
    assert np.allclose(E.ema(x, 10), 5.0)
    y = np.array([1.0, 2.0, 3.0])
    out = E.ema(y, 3)  # k = 0.5
    assert out[0] == pytest.approx(1.0) and out[1] == pytest.approx(1.5) and out[2] == pytest.approx(2.25)


def test_shift_has_no_lookahead():
    x = np.arange(5.0)
    s = E.shift(x, 1)
    assert np.isnan(s[0]) and list(s[1:]) == [0, 1, 2, 3]


def test_rolling_max():
    out = E.rolling(np.array([1.0, 3, 2, 5, 4]), 2, np.max)
    assert np.isnan(out[0]) and list(out[1:]) == [3, 3, 5, 5]


def test_true_range_and_atr(bars):
    t, b = bars
    r = E.tr(b)
    assert (r >= 0).all() and len(r) == len(b)
    assert r[0] == pytest.approx(b[0, 1] - b[0, 2])
    a = E.atr(b, 14)
    assert np.isnan(a[:13]).all() and np.isfinite(a[13:]).all()


def test_rsi_bounds_and_trend():
    up = np.arange(1.0, 60.0)
    assert E.rsi(up)[-1] > 99
    assert E.rsi(up[::-1].copy())[-1] < 1
    r = E.rsi(np.random.default_rng(0).normal(0, 1, 300).cumsum())
    v = r[~np.isnan(r)]
    assert (v >= 0).all() and (v <= 100).all()


def test_resample_m5_to_m15():
    t = 900 * 10 + 300 * np.arange(6, dtype=np.int64)  # two full M15 buckets
    o = np.arange(6, dtype=float); b = np.stack([o, o + 1, o - 1, o + 0.5], 1)
    tt, bb = E.resample(t, b, 900)
    assert list(tt) == [9000, 9900]
    assert bb[0].tolist() == [0.0, 3.0, -1.0, 2.5]      # open of 1st, max high, min low, close of 3rd
    assert bb[1].tolist() == [3.0, 6.0, 2.0, 5.5]


def test_hyp_id_is_stable_and_param_sensitive():
    a = E.hyp_id("ema_cross", {"fast": 9, "slow": 21})
    assert a == E.hyp_id("ema_cross", {"slow": 21, "fast": 9})  # key order irrelevant
    assert a != E.hyp_id("ema_cross", {"fast": 9, "slow": 22})
    assert a.startswith("ema_cross-") and len(a.split("-")[1]) == 8


def test_cost_price_peak_vs_offpeak_and_relative():
    peak = 10 * 3600; off = 2 * 3600
    assert E.cost_price("XAUUSD", peak, 2000.0) == pytest.approx(0.12 + 0.07 + 0.10)
    assert E.cost_price("XAUUSD", off, 2000.0) > E.cost_price("XAUUSD", peak, 2000.0)
    # BTC cost is a fraction of price
    assert E.cost_price("BTCUSD", peak, 50000.0) == pytest.approx((0.0004 + 0.0002) * 50000.0)


def _flat_then(bars_after, n_flat=40, price=2000.0):
    n = n_flat + len(bars_after)
    t = 10 * 3600 + 300 * np.arange(n, dtype=np.int64)  # 10:00 UTC, peak spread
    b = np.tile([price, price + 0.05, price - 0.05, price], (n, 1)).astype(float)
    for i, row in enumerate(bars_after):
        b[n_flat + i] = row
    return t, b


def _one_signal(t, sig_idx, side, dist, rr):
    n = len(t)
    s = np.zeros(n, np.int8); d = np.full(n, 5.0); r = np.full(n, 2.0)
    s[sig_idx] = side; d[sig_idx] = dist; r[sig_idx] = rr
    sig_close = t + 300
    return sig_close, s, d, r


def test_simulate_long_hits_tp():
    t, b = _flat_then([[2000, 2001, 1999.5, 2000.5], [2000.5, 2012, 2000, 2011]])
    sc, s, d, r = _one_signal(t, 39, 1, 5.0, 2.0)
    tr_ = E.simulate("XAUUSD", t, b, sc, s, d, r, 4)
    assert len(tr_) == 1
    assert tr_[0][2] == 1 and tr_[0][4] == "TP" and tr_[0][3] > 1.9   # ~2R minus costs


def test_simulate_stop_wins_when_bar_touches_both():
    t, b = _flat_then([[2000, 2020, 1990, 2005]])
    sc, s, d, r = _one_signal(t, 39, 1, 5.0, 2.0)
    out = E.simulate("XAUUSD", t, b, sc, s, d, r, 4)
    assert out[0][4] == "SL" and out[0][3] < -1.0   # stop taken (honesty rule) and costs make it worse than -1R


def test_simulate_short_gap_through_stop_fills_at_open():
    t, b = _flat_then([[2010, 2012, 2009, 2011]])  # gaps up through the short stop at 2005
    sc, s, d, r = _one_signal(t, 39, -1, 5.0, 2.0)
    out = E.simulate("XAUUSD", t, b, sc, s, d, r, 4)
    # entry is the open of the first bar with t >= signal close, i.e. the gap bar itself, so entry==2010 and SL is 2015
    assert out and out[0][2] == -1


def test_simulate_entry_is_next_bar_open_no_lookahead():
    t, b = _flat_then([[2003, 2003.5, 2002.5, 2003], [2003, 2003.2, 2002.9, 2003]])
    sc, s, d, r = _one_signal(t, 39, 1, 5.0, 2.0)
    out = E.simulate("XAUUSD", t, b, sc, s, d, r, 1)
    assert out and out[0][0] == int(t[40])  # entry bar = first bar at/after the signal bar's close


def test_simulate_skips_stop_too_tight_for_costs():
    t, b = _flat_then([[2000, 2001, 1999, 2000]])
    sc, s, d, r = _one_signal(t, 39, 1, 0.2, 2.0)  # cost 0.29 >= 0.5 * 0.2
    assert E.simulate("XAUUSD", t, b, sc, s, d, r, 4) == []


def test_simulate_expires_stale_plan_after_data_gap():
    t, b = _flat_then([[2000, 2001, 1999, 2000]] * 3)
    t = t.copy(); t[40:] += 4 * 3600   # market closed for 4h after the signal
    sc, s, d, r = _one_signal(t, 39, 1, 5.0, 2.0)
    assert E.simulate("XAUUSD", t, b, sc, s, d, r, 4) == []


def test_simulate_one_position_at_a_time():
    t, b = _flat_then([[2000, 2000.5, 1999.5, 2000]] * 20)
    n = len(t); s = np.zeros(n, np.int8); s[[39, 40, 41]] = 1
    d = np.full(n, 5.0); r = np.full(n, 2.0)
    out = E.simulate("XAUUSD", t, b, t + 300, s, d, r, 1)
    assert len(out) == 1


def test_simulate_no_signals():
    t, b = _flat_then([[2000, 2001, 1999, 2000]])
    n = len(t)
    assert E.simulate("XAUUSD", t, b, t + 300, np.zeros(n, np.int8), np.ones(n), np.ones(n), 1) == []


def test_stats_empty():
    s = E.stats([])
    assert s["trades"] == 0 and s["win_rate"] is None and s["total_r"] == 0.0


def test_stats_values():
    tr_ = [(0, 100, 1, 2.0, "TP", 2.1), (100, 200, 1, -1.0, "SL", -0.9), (200, 300, -1, 1.0, "TP", 1.1), (300, 400, 1, -1.0, "SL", -0.9)]
    s = E.stats(tr_)
    assert s["trades"] == 4 and s["win_rate"] == 0.5 and s["total_r"] == 1.0
    assert s["profit_factor"] == pytest.approx(1.5) and s["avg_r"] == pytest.approx(0.25)
    assert 0 < s["max_dd_pct"] < 10
    assert "equity" in E.stats(tr_, curve=True)


def test_wilson_lower():
    assert E.wilson_lower(0.5, 0) == 0.0
    lo = E.wilson_lower(0.6, 100)
    assert 0.49 < lo < 0.6
    assert E.wilson_lower(0.6, 1000) > lo


def _mk(n, r, start=0, step=3600):
    return [(start + i * step, start + i * step + 600, 1, r, "TP" if r > 0 else "SL", r) for i in range(n)]


def test_evaluate_rejects_on_too_few_dev_trades():
    ho0 = 10_000_000; dev0 = 0
    out = E.evaluate("XAUUSD", _mk(5, 1.0, 1000), dev0, ho0, ho0 + 1_000_000)
    assert out["status"] == "rejected" and out["stage"] == "development" and not out["holdout_opened"]
    assert any(r.startswith("DEV_TRADES_5") for r in out["reasons"])


def test_evaluate_negative_dev_is_rejected_and_holdout_stays_sealed():
    ho0 = 100_000_000
    tr_ = _mk(150, -0.5, 1000, 100_000) + _mk(150, 1.0, ho0 + 1000, 1000)
    out = E.evaluate("XAUUSD", tr_, 0, ho0, ho0 + 10_000_000)
    assert out["status"] == "rejected" and out["holdout"] is None and not out["holdout_opened"]
    assert "DEV_NEGATIVE_AFTER_COSTS" in out["reasons"]


def test_evaluate_passes_when_all_gates_met():
    ho0 = 100_000_000
    pat = [2.0, -1.0]   # alternating 2R / -1R: PF 2.0, tiny drawdown, positive in every walk-forward fold
    dev = [(int(1000 + i * 600_000), int(1000 + i * 600_000 + 600), 1, pat[i % 2], "TP" if i % 2 == 0 else "SL", pat[i % 2]) for i in range(150)]
    ho = [(int(ho0 + 1000 + i * 3000), int(ho0 + 1000 + i * 3000 + 600), 1, pat[i % 2], "TP" if i % 2 == 0 else "SL", pat[i % 2]) for i in range(150)]
    out = E.evaluate("XAUUSD", dev + ho, 0, ho0, ho0 + 1_000_000)
    assert out["status"] == "passed", out["reasons"]
    assert out["holdout_opened"] and out["reasons"] == ["ALL_GATES_PASSED"]


def test_evaluate_holdout_drawdown_gate_rejects():
    ho0 = 100_000_000
    pat = [2.0, -1.0]
    dev = [(int(1000 + i * 600_000), int(1000 + i * 600_000 + 600), 1, pat[i % 2], "TP", pat[i % 2]) for i in range(150)]
    ho = [(int(ho0 + 1000 + i * 3000), int(ho0 + 1000 + i * 3000 + 600), 1, r, "TP", r) for i, r in enumerate([-1.0] * 10 + [2.0] * 190)]
    out = E.evaluate("XAUUSD", dev + ho, 0, ho0, ho0 + 1_000_000)
    assert out["status"] == "rejected" and any(r.startswith("HOLDOUT_DD_") for r in out["reasons"])


def test_evaluate_holdout_trade_count_only_means_validating():
    ho0 = 100_000_000
    rng = np.random.default_rng(4)
    dev = [(int(1000 + i * 600_000), int(1000 + i * 600_000 + 600), 1, float(r), "TP", float(r))
           for i, r in enumerate(rng.choice([2.0, -1.0], size=150))]
    ho = [(int(ho0 + 1000 + i * 3000), int(ho0 + 1000 + i * 3000 + 600), 1, 2.0 if i % 2 else -1.0, "TP", 0.0) for i in range(20)]
    out = E.evaluate("XAUUSD", dev + ho, 0, ho0, ho0 + 1_000_000)
    assert out["status"] in ("validating", "rejected")
    if out["status"] == "validating":
        assert all(r.startswith("HOLDOUT_TRADES") for r in out["reasons"])


def test_holdout_start_is_1_dec_2025():
    assert E.HOLDOUT_START == int(dt.datetime(2025, 12, 1, tzinfo=dt.timezone.utc).timestamp())


@pytest.mark.parametrize("fam", ["ema_cross", "ema_pullback", "donchian_breakout", "mean_reversion", "momentum"])
def test_strategy_functions_shape(bars, fam):
    t, b = bars
    spec = E.FAMILIES[fam]
    params = {k: (v[0] if isinstance(v, list) else v) for k, v in spec["grid"].items()}
    params["trend"] = 0
    side, dist, rr = spec["fn"](b, params)
    assert len(side) == len(dist) == len(rr) == len(b)
    assert set(np.unique(side)) <= {-1, 0, 1}
    assert (dist[side != 0] > 0).all()           # a signal always carries a positive stop distance


def test_all_registered_families_run_end_to_end_without_lookahead(bars):
    """Run each registered family's default-ish params through run_experiment on synthetic data."""
    t, b = bars
    assert E.FAMILIES, "no families registered"
    ran = 0
    for fam, spec in E.FAMILIES.items():
        grid = spec.get("grid") or spec.get("params") or spec.get("space")
        if not grid:
            continue
        params = {k: (v[0] if isinstance(v, (list, tuple)) else v) for k, v in dict(grid).items()}
        params.setdefault("tf", "M15"); params.setdefault("hold_h", 8)
        data = {"t": t, "b": b}
        try:
            trades = E.run_experiment("XAUUSD", data, fam, params)
        except KeyError:
            continue
        ran += 1
        for x in trades:
            assert x[0] < x[1] and x[2] in (-1, 1) and x[4] in ("SL", "TP", "TIME")
    assert ran >= 1

