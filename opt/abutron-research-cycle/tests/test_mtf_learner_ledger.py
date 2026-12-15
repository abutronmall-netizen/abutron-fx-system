import os, json, datetime as dt
import numpy as np
import pytest
import engine as E
import mtf as M
import ros_learner as RL
import ros_ledger as LG
from conftest import make_bars


# ------------------------------------------------------------------ mtf
def test_asof_never_looks_ahead():
    tc = np.array([100, 200, 300]); vals = np.array([1, 2, 3])
    out = M._asof(tc, vals, np.array([50, 100, 199, 200, 999]), fill=-9)
    assert out.tolist() == [-9, 1, 1, 2, 3]


def test_ffill_respects_max_age():
    x = np.array([np.nan, 1.0, np.nan, np.nan, np.nan, 2.0])
    out = M._ffill(x, 2)
    assert np.isnan(out[0]) and out[1] == 1.0 and out[2] == 1.0 and out[3] == 1.0 and np.isnan(out[4]) and out[5] == 2.0


def test_fractals_are_confirmed_two_bars_late():
    hi = np.array([1, 2, 5, 2, 1, 1, 1.0]); lo = hi - 0.5
    b = np.stack([hi, hi, lo, hi], 1)
    clo, chi = M._fractals(b)
    assert chi[4] == 5.0              # pivot at index 2 is only known at index 4
    assert np.isnan(chi[:4]).all()


def test_h4_direction_warmup_and_alignment():
    t, b = make_bars(n=12 * 24 * 60, seed=5)   # 60 days of M5
    for mode in ("ema200", "ema50_200"):
        tc, d = M.h4_direction(t, b, mode)
        assert len(tc) == len(d) and set(np.unique(d)) <= {-1, 0, 1}
        assert (d[:200] == 0).all()           # warm-up is flat
        assert (np.diff(tc) > 0).all()


def test_mtf_families_registered_in_engine():
    assert any(k.startswith("mtf_") for k in E.FAMILIES), "mtf families should be merged into engine.FAMILIES"


def test_mtf_run_returns_wellformed_trades():
    t, b = make_bars(n=12 * 24 * 90, seed=11, vol=1.0)
    ran = 0
    for fam, spec in E.FAMILIES.items():
        if not fam.startswith("mtf_"):
            continue
        params = {k: (v[0] if isinstance(v, list) else v) for k, v in spec["grid"].items()}
        trades = E.run_experiment("XAUUSD", {"t": t, "b": b}, fam, params)
        ran += 1
        for x in trades:
            assert x[0] < x[1] and x[2] in (-1, 1)
    assert ran >= 1


# ------------------------------------------------------------------ ros_learner
def test_learner_output_dir_is_redirected_to_temp():
    assert RL.OUT == os.environ["ROS_LEARNER_OUT"]
    assert not RL.OUT.startswith("/var/lib/")


def test_iso_ts_roundtrip():
    assert RL.iso(0) == "1970-01-01T00:00:00Z"
    assert RL.ts("2026-01-01T00:00:00Z") == RL.Y0


@pytest.mark.parametrize("hour,name", [(0, "ASIA"), (6, "ASIA"), (7, "LONDON"), (12, "NY"), (17, "LATE_NY"), (22, "ROLLOVER"), (23, "ROLLOVER")])
def test_session_buckets(hour, name):
    assert RL.session(hour * 3600 + 5) == name


def test_atomic_json_write_and_read(tmp_path):
    p = str(tmp_path / "x.json")
    RL.wj(p, {"a": 1})
    assert RL.rj(p) == {"a": 1}
    assert RL.rj(str(tmp_path / "missing.json"), "dflt") == "dflt"
    assert [f for f in os.listdir(tmp_path) if f.startswith(".rosl-")] == []   # temp file replaced, not left behind


def test_jl_skips_bad_lines(tmp_path):
    p = tmp_path / "l.jsonl"; p.write_text('{"a":1}\nnot json\n{"b":2}\n')
    assert RL.jl(str(p)) == [{"a": 1}, {"b": 2}]
    assert RL.jl(str(tmp_path / "nope")) == []


def test_learner_stats_empty_and_values():
    s = RL.stats([{"t_exit": 3, "R": -1.0, "net_usd": -10}, {"t_exit": 1, "R": 2.0, "net_usd": 20}, {"t_exit": 2, "R": 1.0, "net_usd": 5}])
    assert s["trades"] == 3 and s["wins"] == 2 and s["total_r"] == 2.0
    assert s["max_dd_r"] == 1.0 and s["pf_r"] == pytest.approx(3.0) and s["usd"] == 15
    z = RL.stats([])
    assert z["trades"] == 0 and z["win_rate"] is None


# ------------------------------------------------------------------ ros_ledger
def test_ledger_writes_go_to_redirected_dir():
    assert LG.OUT == os.environ["ROS_LEARNER_OUT"]


def test_ro_connection_is_read_only(tmp_path):
    import sqlite3
    p = str(tmp_path / "t.sqlite")
    c = sqlite3.connect(p); c.execute("create table t(a)"); c.execute("insert into t values (1)"); c.commit(); c.close()
    ro = LG.ro(p)
    assert ro.execute("select a from t").fetchall() == [(1,)]
    with pytest.raises(sqlite3.OperationalError):
        ro.execute("insert into t values (2)")


@pytest.mark.parametrize("raw,want", [("xauusd.a", "XAUUSD"), ("GOLD", "XAUUSD"), ("DE40", "GER40"), ("", ""), (None, "")])
def test_nsym(raw, want):
    assert LG.nsym(raw) == want


def test_pts_and_fnum():
    assert LG.pts("2026-01-01T00:00:00Z") == RL.Y0
    assert LG.pts("garbage") is None and LG.pts(None) is None and LG.pts("") is None
    assert LG.fnum("1.5") == 1.5 and LG.fnum(0) is None and LG.fnum("x") is None


def test_vpp_default():
    assert LG.vpp_default("XAUUSD") == 100.0
    assert LG.vpp_default("EURUSD") == 100000.0
    assert LG.vpp_default("USDJPY", 150.0) == pytest.approx(100000.0 / 150.0)
    assert LG.vpp_default("BTCUSD") == 1.0 and LG.vpp_default("GER40") == 1.0


def test_r_of():
    assert LG.r_of(100.0, 2000.0, 1990.0, 0.1, 100.0) == pytest.approx(1.0)
    assert LG.r_of(100.0, 2000.0, 0, 0.1, 100.0) is None
    assert LG.r_of(100.0, 2000.0, 2000.0, 0.1, 100.0) is None


def test_own_vpp_derives_from_gross_else_default():
    assert LG.own_vpp("XAUUSD", 2000.0, 2010.0, 1, 0.1, 100.0) == pytest.approx(100.0)
    assert LG.own_vpp("XAUUSD", 2000.0, 2000.0, 1, 0.1, 0.0) == 100.0


def test_rstats_and_card_and_verdict():
    s = LG.rstats([1.0, -2.0, 3.0])
    assert s["trades"] == 3 and s["total_r"] == 2.0 and s["max_dd_r"] == 2.0 and s["pf"] == pytest.approx(2.0)
    assert LG.rstats([]) == {"trades": 0}
    rows = [dict(net_usd=10.0 if i % 2 == 0 else -4.0, R=1.0 if i % 2 == 0 else -0.5, acct="a", t_exit=i, exit_utc="2026-01-01T00:00:%02dZ" % i, entry_utc="2026-01-01T00:00:00Z") for i in range(12)]
    c = LG.card(rows)
    assert c["trades"] == 12 and c["wins"] == 6 and c["net_usd"] == 36.0 and c["accounts"] == ["a"]
    assert LG.verdict(c) == "ON"
    assert LG.verdict(dict(trades=3, pf_usd=2, net_usd=5)) == "INSUFFICIENT_DATA"
    assert LG.verdict(dict(trades=50, pf_usd=0.5, net_usd=-5)) == "OFF"
    assert LG.verdict(dict(trades=50, pf_usd=0.95, net_usd=1)) == "REVIEW"


def test_quantile_helper():
    assert LG._q([]) is None
    q = LG._q([1, 2, 3, 4, 5])
    assert q["n"] == 5 and q["median"] == 3.0

