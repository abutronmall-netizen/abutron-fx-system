"""Read-only tests for ros_fixes (a module the live 9839 runners use). Nothing here edits or writes it."""
import json
import numpy as np
import pytest
import ros_fixes as F

SID_H4 = "lineup_williams-c1b:XAUUSD"
SID_LON = "mtf_momentum-a1496e46:XAUUSD"
SID_ASIA = "lineup_session-asia0712:XAUUSD"


@pytest.fixture(autouse=True)
def _fixes_on(monkeypatch):
    monkeypatch.delenv("RC_FIXES_OFF", raising=False)
    monkeypatch.delenv("RC_PULLBACK_OFF", raising=False)
    # fake H4 series: bar closes at t4+14400; trend +1 from the second bar on, -1 on the third
    t4 = np.array([0, 14400, 28800]); d4 = np.array([0, 1, -1])
    monkeypatch.setitem(F._C, "XAUUSD", (t4, d4))


def test_kill_switch_returns_inputs_unchanged(monkeypatch):
    monkeypatch.setenv("RC_FIXES_OFF", "1")
    assert F.apply(SID_H4, 1, 50000, 5.0, 2.0) == (None, 5.0, 2.0, None)


def test_unknown_strategy_unchanged():
    assert F.apply("nope:XAUUSD", 1, 50000, 5.0, 2.0) == (None, 5.0, 2.0, None)


def test_h4_trend_uses_only_closed_bars():
    assert F.h4_trend_at(14399)[0] == 0                 # first bar not yet closed -> before any data
    assert F.h4_trend_at(14400)[0] == 0                 # bar 0 closed, trend 0
    assert F.h4_trend_at(28800)[0] == 1                 # bar 1 closed exactly now
    assert F.h4_trend_at(43200)[0] == -1
    assert F.h4_trend_at(-5) == (0, None)


def test_against_h4_trend_is_skipped_and_with_trend_allowed():
    skip, d, R, note = F.apply(SID_H4, -1, 30000, 5.0, 2.0)   # trend is +1 at t=30000 -> SELL is against
    assert skip == "FIX_SKIP_AGAINST_H4_TREND" and d == 5.0 and R == 2.0
    skip, d, R, note = F.apply(SID_H4, 1, 30000, 5.0, 2.0)
    assert skip is None and "OK" in note


def test_london_session_skipped_only_07_to_12_utc():
    assert F.apply(SID_LON, 1, 8 * 3600, 5.0, 2.0)[0] == "FIX_SKIP_LONDON_SESSION_07_12_UTC"
    assert F.apply(SID_LON, 1, 12 * 3600, 5.0, 2.0)[0] is None
    assert F.apply(SID_LON, 1, 6 * 3600 + 3599, 5.0, 2.0)[0] is None


def test_wider_stop_keeps_same_tp_distance():
    skip, d, R, _ = F.apply(SID_ASIA, 1, 1000, 5.0, 3.0)
    assert skip is None and d == 10.0 and R == 1.5
    assert d * R == pytest.approx(5.0 * 3.0)        # take-profit price distance unchanged


def test_signal_window_and_pullback_switches(monkeypatch):
    assert F.pullback_on(SID_H4) and not F.pullback_on("donchian_breakout-a26b0663:XAUUSD")
    assert F.signal_window(SID_H4, 600) == 1800 and F.signal_window("other", 600) == 600
    monkeypatch.setenv("RC_PULLBACK_OFF", "1")
    assert not F.pullback_on(SID_H4) and F.pullback(SID_H4, 1, 2000.0, 5.0, 2.0, 4.0, 1000) is None


def test_pullback_buy_plan_geometry():
    p = F.pullback(SID_H4, 1, 2000.0, 5.0, 2.0, 4.0, 1000, now=1000)
    assert p["entry"] == 1998.0                        # 0.5 * range below the signal close
    assert p["stop"] == 1995.0 and p["target"] == 2010.0   # structural SL / original TP unchanged
    assert p["stop_distance"] == 3.0 and p["r_multiple"] == pytest.approx(4.0)
    assert p["rc_limit_expires_t"] == 1000 + 6 * 300


def test_pullback_sell_plan_is_mirrored():
    p = F.pullback(SID_H4, -1, 2000.0, 5.0, 2.0, 4.0, 1000)
    assert p["entry"] == 2002.0 and p["stop"] == 2005.0 and p["target"] == 1990.0


def test_pullback_skips_invalid_level_and_expired():
    assert F.pullback(SID_H4, 1, 2000.0, 5.0, 2.0, 20.0, 1000) == {"_skip": "PULLBACK_LEVEL_INVALID"}   # limit beyond the stop
    assert F.pullback(SID_H4, 1, 2000.0, 5.0, 2.0, 0.0, 1000) == {"_skip": "PULLBACK_LEVEL_INVALID"}    # zero range
    assert F.pullback(SID_H4, 1, 2000.0, 5.0, 2.0, 4.0, 1000, now=1000 + 6 * 300 + 1) == {"_skip": "PULLBACK_EXPIRED_UNFILLED"}


def test_write_sidecar_goes_to_temp_file(tmp_path, monkeypatch):
    target = str(tmp_path / "h4.json")
    monkeypatch.setattr(F, "SIDECAR", target)
    out = F.write_sidecar(now=30000)
    on_disk = json.load(open(target))
    assert on_disk["trend"] == 1 == out["trend"] and on_disk["schema"] == "abutron.rc.h4_trend.v1"
    assert not (tmp_path / "h4.json.tmp").exists()

