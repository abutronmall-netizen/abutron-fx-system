"""IC terminal M1 history backfill + all-timeframe continuity (David 11 Dec 2026 12:48 SAST)."""
import os, sys, struct, datetime as dt
import numpy as np
import pytest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rc"))
import feed_guard as G
import hcc_backfill as H

def ts(*a): return int(dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp())

def write_hcc(path, rows, junk=3):
    """header junk + 60-byte records: int64 t, 4 x f8 OHLC, int64 vol, int32 spread, int64 real vol (+4 pad)"""
    b = bytearray(b"\x07" * junk)
    for t, o, h, l, c in rows: b += struct.pack("<q4dqiq", t, o, h, l, c, 5, 1, 0)
    open(path, "wb").write(bytes(b))

def m1_rows(t0, n, start=100.0, step=0.01, bt=None):
    out = []
    for i in range(n):
        c = start + step * i + 0.003 * ((i * 7) % 5); o = c - 0.004
        out.append((t0 + 60 * i, o, c + 0.02, o - 0.02, c))
    return out

def test_parse_hcc_roundtrip_any_alignment(tmp_path):
    rows = m1_rows(1_780_000_020 - 1_780_000_020 % 60, 40)
    for junk in (0, 3, 5):
        p = tmp_path / ("a%d.hcc" % junk); write_hcc(str(p), rows, junk)
        t, a = H.parse_hcc(str(p))
        keep = rows[:-2]          # the scan needs a following record to confirm one, so the last two records of a file are not returned
        assert t.tolist() == [r[0] for r in keep]
        assert np.allclose(a, np.array([r[1:] for r in keep]))

def test_parse_hcc_rejects_garbage(tmp_path):
    p = tmp_path / "g.hcc"; open(p, "wb").write(os.urandom(4000))
    t, a = H.parse_hcc(str(p)); assert len(t) == 0

def test_to_utc_dst_rule():
    w = ts(2026, 1, 12, 12, 0) + 7200       # broker stamp for Jan 12 12:00 UTC (+2)
    s = ts(2026, 7, 8, 12, 0) + 10800       # +3 in July
    assert H.to_utc([w, s]).tolist() == [ts(2026, 1, 12, 12, 0), ts(2026, 7, 8, 12, 0)]
    # 2026: DST starts Sun 8 Mar, ends Sun 1 Nov
    assert H.to_utc([ts(2026, 3, 9, 12) + 10800])[0] == ts(2026, 3, 9, 12)
    assert H.to_utc([ts(2026, 11, 2, 12) + 7200])[0] == ts(2026, 11, 2, 12)

def test_m5_from_m1_aggregation():
    t = np.array([300, 360, 420, 600], np.int64)
    a = np.array([[1, 2, 0.5, 1.5], [1.5, 3, 1, 2], [2, 2.5, 1.9, 2.2], [5, 6, 4, 5.5]])
    t5, a5 = H.m5_from_m1(t, a)
    assert t5.tolist() == [300, 600] and a5[0].tolist() == [1, 3, 0.5, 2.2] and a5[1].tolist() == [5, 6, 4, 5.5]

def test_stale_mask_step_scales_run_length():
    t = ts(2026, 12, 3, 10, 0) + 60 * np.arange(60, dtype=np.int64)
    a = np.tile([[100.0, 100.0, 100.0, 100.0]], (60, 1))
    assert not G.stale_mask(t[:20], a[:20], "XAUUSD", step=60).any()       # 20 flat minutes: a quiet market, not stale
    assert G.stale_mask(t, a, "XAUUSD", step=60).all()                      # an hour flat: stale

def test_resample_tf_and_continuity():
    t = ts(2026, 12, 7, 0, 0) + 300 * np.arange(12 * 24 * 3, dtype=np.int64)
    a = np.stack([np.full(len(t), 10.0)] * 4, 1) + np.arange(len(t))[:, None] * 0.001
    for tf, n in (("M15", 3), ("M30", 6), ("H1", 12), ("H4", 48), ("D1", 288)):
        tt, aa = G.resample_tf(t, a, tf); assert len(tt) * n == len(t) or tf == "D1", tf
        assert aa[0, 0] == a[0, 0] and aa[0, 3] == a[n - 1, 3] and aa[0, 1] >= aa[0, 3]
    tm, am = G.resample_tf(t, a, "MN"); assert len(tm) == 1
    tw, aw = G.resample_tf(t, a, "W1"); assert len(tw) >= 1
    c = G.continuity(t, a, "XAUUSD", t[0], t[-1])
    assert c is not None

def test_build_fills_hole_with_basis(tmp_path, monkeypatch):
    hist = tmp_path / "history"; hist.mkdir()
    term = tmp_path / "terms" / "ICM" / "history"; (term / "XAUUSD").mkdir(parents=True)
    monkeypatch.setattr(H, "TERMS", str(tmp_path / "terms" / "*" / "history")); monkeypatch.setattr(H, "ARCH", str(tmp_path / "bars"))
    # system M5: Tue 3 Mar..Fri 6 Mar 2026 (winter broker time) with a 14 h hole; IC M1 covers everything, IC = system + 0.5
    t0 = ts(2026, 3, 3, 0, 0); n = 12 * 24 * 3
    t5 = t0 + 300 * np.arange(n, dtype=np.int64); c = 2000 + 0.05 * np.arange(n)
    a5 = np.stack([c - 0.02, c + 0.1, c - 0.1, c], 1)
    keep = ~((t5 >= ts(2026, 3, 4, 6)) & (t5 < ts(2026, 3, 4, 20)))
    np.savez(hist / "m5_XAUUSD.npz", t=t5[keep], a=a5[keep])
    rows = []
    for i in range(n * 5):
        tu = t0 + 60 * i; k = i // 5; cc = c[k] + 0.5
        rows.append((tu + 7200, cc - 0.02, cc + 0.1, cc - 0.1, cc))
    write_hcc(str(term / "XAUUSD" / "2026.hcc"), rows)
    r = H.build("XAUUSD", str(hist))
    assert r["m5_rows"] >= 14 * 12 - 1 and r["m1_rows"] >= 14 * 60 - 5
    d = np.load(hist / "backfill_m5_XAUUSD.npz"); m = (d["t"] >= ts(2026, 3, 4, 7)) & (d["t"] <= ts(2026, 3, 4, 19))
    assert m.sum() >= 12 * 12 and (d["src"][m] == 6).all()
    # basis removed: filled closes sit on the system price line (IC - 0.5)
    exp = 2000 + 0.05 * ((d["t"][m] - t0) // 300)
    assert np.abs(d["a"][m][:, 3] - exp).max() < 0.2
    # the loaders now see no gap
    tt, aa, info = G.clean(t5[keep], a5[keep], "XAUUSD", str(hist))
    assert info["backfilled"] >= 14 * 12 - 1 and not info["gaps"]

def test_build_without_terminal_history(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "TERMS", str(tmp_path / "none" / "*"))
    r = H.build("XAUUSD", str(tmp_path), write=False); assert r.get("note")

def test_kill_switch(monkeypatch, capsys):
    monkeypatch.setenv("RC_FEED_GUARD_OFF", "1"); assert H.main() == 0

def test_break_start_pseudo_bar_dropped():
    tb = ts(2026, 12, 8, 0, 0)                      # a broker-midnight stamp
    t = np.array([tb - 180, tb - 120, tb, tb + 3600 + 60, tb + 3600 + 120], np.int64); a = np.tile([[1.0, 2.0, 0.5, 1.5]], (5, 1))
    t2, a2 = H.drop_break_start(t, a)
    assert tb not in t2.tolist() and len(t2) == 4
    t = np.array([tb - 60, tb, tb + 60], np.int64)      # a continuously trading symbol keeps its broker-midnight bar
    t3, _ = H.drop_break_start(t, np.tile([[1.0, 2.0, 0.5, 1.5]], (3, 1))); assert len(t3) == 3

def test_build_purges_stale_terminal_rows(tmp_path, monkeypatch):
    test_build_fills_hole_with_basis(tmp_path, monkeypatch)
    hist = tmp_path / "history"; d = np.load(hist / "backfill_m5_XAUUSD.npz"); far = ts(2026, 2, 1, 12, 0)
    np.savez(hist / "backfill_m5_XAUUSD.npz", t=np.r_[d["t"], far], a=np.r_[d["a"], [[1, 2, 0.5, 1.5]]], src=np.r_[d["src"], np.int8(6)])
    H.build("XAUUSD", str(hist)); d2 = np.load(hist / "backfill_m5_XAUUSD.npz")
    assert far not in d2["t"].tolist()
