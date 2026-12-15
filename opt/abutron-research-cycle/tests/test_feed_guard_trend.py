"""Feed guard + swing-structure trend (David 11 Dec 2026 12:08 / 12:11 SAST)."""
import os, sys, types, datetime as dt
import numpy as np
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rc"))
import feed_guard as G
import structure_trend as ST

def ts(*a): return int(dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp())

def series(t0, n, start=100.0, step=0.1):
    t = t0 + 300 * np.arange(n, dtype=np.int64)
    c = start + step * np.arange(n); o = np.r_[start, c[:-1]]
    a = np.stack([o, np.maximum(o, c) + 0.05, np.minimum(o, c) - 0.05, c], 1)
    return t, a

def test_weekend_bars_dropped_not_btc():
    t = np.array([ts(2026, 12, 4, 21, 55), ts(2026, 12, 4, 22, 0), ts(2026, 12, 5, 10, 0), ts(2026, 12, 6, 19, 55), ts(2026, 12, 6, 23, 0)])
    assert G.weekend_mask(t, "XAUUSD").tolist() == [False, True, True, True, False]
    assert not G.weekend_mask(t, "BTCUSD").any()

def test_shifted_duplicate_run_dropped():
    t, a = series(ts(2026, 12, 3, 10, 0), 60)
    # re-stamp 12 bars one hour later (broker-offset slip), replacing the real bars there
    a[24:36] = a[12:24]
    bad = G.stale_mask(t, a, "XAUUSD")
    assert bad[24:36].all() and not bad[:24].any() and not bad[36:].any()

def test_short_coincidence_kept():
    t, a = series(ts(2026, 12, 3, 10, 0), 60)
    a[24:27] = a[12:15]
    assert not G.stale_mask(t, a, "XAUUSD").any()

def test_flat_repeated_run_dropped():
    t, a = series(ts(2026, 12, 3, 10, 0), 40)
    a[10:20] = [200.0, 200.0, 200.0, 200.0]
    bad = G.stale_mask(t, a, "EURUSD")
    assert bad[10:20].all() and bad.sum() == 10

def test_gap_detection_ignores_weekend_and_holiday():
    t1, _ = series(ts(2026, 12, 4, 12, 0), 12 * 9)          # Fri 12:00 .. 20:55
    t2, _ = series(ts(2026, 12, 6, 23, 0), 24)              # Sun 23:00
    assert G.gaps(np.r_[t1, t2], "XAUUSD") == []
    t3, _ = series(ts(2026, 11, 13, 12, 0), 12 * 9)
    t4, _ = series(ts(2026, 12, 2, 18, 25), 24)
    g = G.gaps(np.r_[t3, t4], "XAUUSD")
    assert len(g) == 1 and g[0][2] > 3000
    h1, _ = series(ts(2026, 11, 26, 12, 0), 12 * 6)       # 6 h holiday close is not a gap
    h2, _ = series(ts(2026, 11, 26, 23, 0), 12)
    assert G.gaps(np.r_[h1, h2], "XAUUSD") == []

def test_backfill_merge_real_bars_win(tmp_path):
    t, a = series(ts(2026, 12, 1, 0, 0), 300)
    keep = np.r_[np.arange(0, 50), np.arange(250, 300)]
    bt = t[40:260]; ba = a[40:260] + 1000.0
    np.savez(tmp_path / "backfill_m5_XAUUSD.npz", t=bt, a=ba, src=np.ones(len(bt), np.int8))
    t2, a2, info = G.clean(t[keep], a[keep], "XAUUSD", hist_dir=str(tmp_path))
    assert len(t2) == 300 and info["backfilled"] == 200 and info["gaps"] == []
    assert a2[45, 3] == a[45, 3] and a2[100, 3] == a[100, 3] + 1000.0

def test_guard_off_switch(monkeypatch):
    monkeypatch.setenv("RC_FEED_GUARD_OFF", "1")
    t = np.array([ts(2026, 12, 5, 10, 0)]); a = np.ones((1, 4))
    t2, a2, info = G.clean(t, a, "XAUUSD")
    assert len(t2) == 1 and info == {"guard": "OFF"}

def test_auto_fill_from_h1(tmp_path):
    t1, a1 = series(ts(2026, 12, 7, 0, 0), 24)
    t2, a2 = series(ts(2026, 12, 8, 12, 0), 24)
    rows = {int(k): tuple(v) for k, v in zip(np.r_[t1, t2], np.r_[a1, a2])}
    Bar = lambda t, p: types.SimpleNamespace(open_utc=t, open=p, high=p + 1, low=p - 1, close=p)
    h1 = [Bar(ts(2026, 12, 7, h, 0), 50.0 + h) for h in range(3, 24)] + [Bar(ts(2026, 12, 8, h, 0), 80.0 + h) for h in range(0, 12)]
    out = G.fill_rows_from_h1(rows, h1, "XAUUSD", str(tmp_path), persist=True, now=ts(2026, 12, 9))
    assert len(out) > len(rows) and G.gaps(np.array(sorted(out)), "XAUUSD") == []
    d = np.load(tmp_path / "backfill_m5_XAUUSD.npz"); assert (d["src"] == 5).all() and len(d["t"]) == len(out) - len(rows)

def zig(points, per=6):
    """H4-like bars walking linearly between turning points."""
    px = np.concatenate([np.linspace(points[i], points[i + 1], per, endpoint=False) for i in range(len(points) - 1)] + [[points[-1]]])
    o = np.r_[px[0], px[:-1]]
    return np.stack([o, np.maximum(o, px) + 0.5, np.minimum(o, px) - 0.5, px], 1)

def test_structure_up_down_neutral():
    up = zig([100, 110, 104, 116, 108, 122, 114])
    assert ST.trend(up)[-1] == 1
    dn = zig([122, 110, 116, 104, 112, 98, 106])
    assert ST.trend(dn)[-1] == -1
    rng = zig([100, 112, 98, 108, 101, 104])              # lower high + higher low -> neutral
    assert ST.trend(rng)[-1] == 0
    assert ST.trend(up[:5]).tolist() == [0] * 5

def test_structure_is_causal():
    b = zig([100, 110, 104, 116, 108, 122, 114, 130, 90, 95])
    full = ST.trend(b)
    for n in range(5, len(b)):
        assert ST.trend(b[:n])[-1] == full[n - 1]

def test_ros_fixes_modes_and_revert(monkeypatch):
    import ros_fixes as FX
    b = zig([3500, 3600, 3550, 3650, 3600, 3700, 3650], per=40)
    t4 = ts(2026, 6, 1) + 14400 * np.arange(len(b), dtype=np.int64)
    monkeypatch.setattr(FX, "_h4_bars", lambda sym: (t4, b))
    FX._C.clear()
    assert FX.mode_for("donchian_breakout-a26b0663:XAUUSD") == "structure"
    assert FX.mode_for("pullback_fvg_buy-4e9dfb77:XAUUSD") == "structure_ema"
    assert FX.mode_for("lineup_williams-c1b:XAUUSD") == "ema200" and FX.mode_for("unknown") == "ema200"
    tc = int(t4[-1] + 14400)
    assert FX.h4_trend_at(tc, mode="structure")[0] == 1
    monkeypatch.setenv("RC_TREND_MODE", "ema200")
    assert FX.mode_for("donchian_breakout-a26b0663:XAUUSD") == "ema200"
    FX._C.clear()

def test_holiday_closures_are_not_gaps():
    assert [str(G._easter(y)) for y in (2024, 2025, 2026)] == ["2024-03-31", "2025-04-20", "2026-04-05"]
    t1, _ = series(ts(2025, 4, 17, 12, 0), 12 * 9)          # Thu before Good Friday
    t2, _ = series(ts(2025, 4, 20, 23, 0), 24)              # Sunday open
    assert G.gaps(np.r_[t1, t2], "XAUUSD") == []
