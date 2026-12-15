"""Fake daily-break-start bar from the IC terminal history (found 11 Dec 2026 13:50 SAST)."""
import os, sys, datetime as dt
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rc"))
import feed_guard as G

def ts(*a): return int(dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp())

def bars(times, ranges):
    a = []
    for i, r in enumerate(ranges):
        c = 100.0 + 0.37 * ((i * 7) % 11) - 0.21 * (i % 3)          # varying prices: identical flat bars would be dropped as stale
        a.append([c - 0.1, c + r / 2, c - r / 2, c])
    return np.array(times, np.int64), np.array(a, float)

def test_fake_break_bar_detected_real_ones_kept():
    # winter: break starts 22:00 UTC; normal bars every 5 min until 21:55, fake bar at 22:00, resume 23:00
    t = [ts(2026, 12, 8, 20, 0) + 300 * i for i in range(24)] + [ts(2026, 12, 8, 22, 0)] + [ts(2026, 12, 8, 23, 0) + 300 * i for i in range(6)]
    tt, aa = bars(t, [2.0] * 24 + [80.0] + [2.0] * 6)
    m = G.rollover_artifact_mask(tt, aa, "XAUUSD")
    assert m.sum() == 1 and m[24]
    # a real isolated bar at 22:00 with a normal range (holiday) is kept
    tt, aa = bars(t, [2.0] * 24 + [2.5] + [2.0] * 6)
    assert not G.rollover_artifact_mask(tt, aa, "XAUUSD").any()
    # a big bar at 22:00 that is followed by the next 5-min bar (no break) is kept
    t2 = [ts(2026, 12, 8, 20, 0) + 300 * i for i in range(30)]
    tt, aa = bars(t2, [2.0] * 24 + [80.0] + [2.0] * 5)
    assert not G.rollover_artifact_mask(tt, aa, "XAUUSD").any()

def test_clean_drops_fake_bar_coming_from_backfill(tmp_path):
    t = [ts(2026, 12, 8, 20, 0) + 300 * i for i in range(24)] + [ts(2026, 12, 8, 23, 0) + 300 * i for i in range(6)]
    tt, aa = bars(t, [2.0] * 30)
    bt = np.array([ts(2026, 12, 8, 22, 0)], np.int64); ba = np.array([[101.0, 141.0, 61.0, 102.0]])
    np.savez(tmp_path / "backfill_m5_XAUUSD.npz", t=bt, a=ba, src=np.array([6], np.int8))
    ct, ca, info = G.clean(tt, aa, "XAUUSD", str(tmp_path))
    assert ts(2026, 12, 8, 22, 0) not in ct.tolist() and info["rollover_artifacts_dropped"] == 1
