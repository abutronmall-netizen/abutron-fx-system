"""Portal-gate tests for /opt/abutron-ros-live/ros_live_runner.py (Research OS on every portal-enabled LIVE account, David Walker
11 Dec 2026 03:50 SAST). Fake CRM / terminal files / plans in a temp dir; the real ic_demo_runner is imported read-only."""
import json, os, sqlite3, subprocess, sys, tempfile, time, unittest
from pathlib import Path

RUNNER = Path(os.environ.get("ROS_LIVE_RUNNER", "/opt/abutron-ros-live/ros_live_runner.py"))
IC_DIR = "/opt/abutron-ic-demo-trading"
SIDS = ["donchian_breakout-a26b0663:XAUUSD", "mtf_momentum-a1496e46:XAUUSD", "lineup_session-asia0712:XAUUSD", "lineup_williams-c1b:XAUUSD"]
ACCTS = {
    "JM": dict(cid="8fc2da24c2eca29ff1c759a6ea210c55", broker="JustMarkets", server="JustMarkets-LIVE7", ref="100000003304",
               bind="ABXJM_TRADE_BIND_V1", ccy="USC", equity=66.08, cs="1.00", tick=True),
    "UM": dict(cid="f5cc65f382154bf915ffcfd3238c1c60", broker="Ultima Markets", server="UltimaMarkets-Live 1", ref="100000009516",
               bind="ABXUM_TRADE_BIND_V1", ccy="EUR", equity=94.29, cs="100.00", tick=False),
}
BID, ASK = 3660.21, 3660.47


@unittest.skipUnless(RUNNER.exists() and Path(IC_DIR, "ic_demo_runner.py").exists(), "runner not installed")
class Base(unittest.TestCase):
    ACCT = "JM"

    def setUp(self):
        a = self.a = ACCTS[self.ACCT]
        self.td = tempfile.TemporaryDirectory(); d = self.d = Path(self.td.name)
        os.chmod(d, 0o755)
        self.files = d / "Files"; self.files.mkdir()
        try:
            os.chown(self.files, 65534, 65534)    # terminal Files dir is never root-owned
        except PermissionError:
            pass
        self.root = d / "state"
        (d / "allow").write_text("# test\n%s\n" % a["cid"])
        db = sqlite3.connect(str(d / "crm.sqlite3"))
        db.executescript("""create table accounts(id integer, status text);
            create table apex_mt5_connections(id text, broker text, environment text, broker_server text, status text,
              account_reference text, worker_binding text, account_id integer);
            create table apex_trade_controls(connection_id text, desired_enabled integer, effective_enabled integer, last_error text);""")
        db.execute("insert into accounts values(1,'approved')")
        db.execute("insert into apex_mt5_connections values(?,?,?,?,?,?,?,1)", (a["cid"], a["broker"], "LIVE", a["server"], "CONNECTED", a["ref"], "w"))
        db.execute("insert into apex_trade_controls values(?,1,1,null)", (a["cid"],))
        db.commit(); db.close()
        (self.files / (a["bind"] + ".txt")).write_text("%s\n%s\n%s\n%s\nLIVE\n" % (a["bind"], a["cid"], a["ref"], a["server"]))
        (self.files / "ABXVP_ENABLE_V1.txt").write_text("ABXVP_ENABLE_V1\r\n")
        self.write_state()
        (self.files / "ABXRS_STATE_V1.txt").write_text("ABXRS_STATE_V1\n%d\nOPEN\t0\nEND\n" % int(time.time()))
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (d / "research-os.json").write_text(json.dumps({"generated_at": now, "brokers": [{"broker": "ic_markets", "status": "OK", "symbols": []}]}))
        (d / "promoted.json").write_text(json.dumps({"strategies": [{"id": s, "status": "in_demo"} for s in SIDS]}))
        (d / "h4.json").write_text(json.dumps({"t": time.time(), "trend": 1}))
        for n in ("main", "mtf", "lineup"):
            self.write_plan(n, None)
        self.env = dict(os.environ, ROS_ACCT=self.ACCT, ROS_MODE="LIVE_GATED", ABUTRON_IC_CID=a["cid"], ABUTRON_DATA_ROOT=str(self.root),
                        ROS_FILES_DIR=str(self.files), ROS_CRM_DB=str(d / "crm.sqlite3"), ROS_ALLOW_FILE=str(d / "allow"),
                        ROS_IC_RUNNER_DIR=IC_DIR, ROS_ACK_WAIT_S="0", ROS_MAGIC="731306", ROS_RISK_PCT="5.0",
                        ROS_FX_QUOTES_FILE=str(d / "quotes.txt"),
                        ABUTRON_ROS_PLANS=str(d / "research-os.json"), ABUTRON_RC_PLANS="1", ABUTRON_RC_PLANS_FILE=str(d / "plan-main.json"),
                        ABUTRON_RC_PROMOTED_FILE=str(d / "promoted.json"),
                        ABUTRON_RC_PLANS_EXTRA="%s,%s" % (d / "plan-mtf.json", d / "plan-lineup.json"), ABUTRON_RC_H4_TREND_FILE=str(d / "h4.json"),
                        ABUTRON_RC_ALLOW_IDS=",".join(SIDS), ABUTRON_RC_FIX_H4_IDS=SIDS[0], ABUTRON_RC_PORTFOLIO_GATE="opposite_block",
                        ABUTRON_ROS_BOOK_ON="1", ABUTRON_ROS_BOOK_SYMBOLS="NONE_PAUSED", ABUTRON_ROS_NO_FILTERS="1",
                        ABUTRON_ROS_SYMBOLS="XAUUSD.r", ABUTRON_ROS_MAX_AGE_S="1200", ABUTRON_ROS_ZONE_TOL_R="0.15", ABUTRON_ROS_MIN_CONF="0.85",
                        PYTHONDONTWRITEBYTECODE="1")

    def tearDown(self):
        self.td.cleanup()

    def write_state(self, equity=None, free=None, mpl="678.62"):
        a = self.a
        rows = ["FREE_MARGIN\t%.2f" % (free if free is not None else (equity or a["equity"])), "MPL\tXAUUSD\t" + mpl, "VERSION\tX", "ENABLED\t1", "KILLED\t0", "GUARD\tOK", "SERVER\t" + a["server"], "TRADE_MODE\tLIVE", "CURRENCY\t" + a["ccy"],
                "TERM_TRADE_ALLOWED\t1", "ACCT_TRADE_EXPERT\t1", "EQUITY\t%.2f" % (equity or a["equity"]), "BALANCE\t%.2f" % (equity or a["equity"]),
                "SPEC\tXAUUSD\t2\t%.2f\t%.2f\t%s\t0\t0\t0.01\t0.01\t100.00\t1\t0.01000" % (BID, ASK, a["cs"])]
        if a["tick"]:
            rows.append("TICK\tXAUUSD\t0.01000\t1.00000\t1.00\t" + a["ccy"])
        body = "ABXVP_STATE_V1\n%s\n%d\n7200\n" % (a["cid"], int(time.time())) + "\n".join(rows) + "\nEND\t%d\n" % len(rows)
        (self.files / "ABXVP_STATE_V1.txt").write_text(body)

    def write_ros_channel(self, enabled=True, magic="731306", pos=()):
        rows = ["VERSION\tROS1.00", "ROS_MAGIC\t" + magic, "ENABLED\t" + ("1" if enabled else "0"), "MAX_OPEN\t3", "MAXLOT\t0.10"] + list(pos)
        body = "ABXROS_STATE_V1\n%s\n%d\n7200\n" % (self.a["cid"], int(time.time())) + "\n".join(rows) + "\nEND\t%d\n" % len(rows)
        (self.files / "ABXROS_STATE_V1.txt").write_text(body)

    def set_switch(self, desired, effective):
        db = sqlite3.connect(str(self.d / "crm.sqlite3")); db.execute("update apex_trade_controls set desired_enabled=?, effective_enabled=?", (desired, effective)); db.commit(); db.close()

    def write_plan(self, name, plan, sid=None):
        gen = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        syms = []
        if plan:
            p = dict(dict(source="research_cycle:" + sid, strategy_id=sid, status="PLAN", confidence=0.5), **plan)
            syms = [{"symbol": "XAUUSD", "plan": p}]
        (self.d / ("plan-%s.json" % name)).write_text(json.dumps({"generated_at": gen, "brokers": [{"broker": "ic_markets", "status": "OK", "symbols": syms}]}))

    def lineup_buy(self, stop_dist, ep="ep1"):
        p = dict(direction="BUY", entry=ASK, stop=round(ASK - stop_dist, 2), target=round(ASK + 3 * stop_dist, 2), stop_distance=stop_dist,
                 entry_zone={"market": ASK, "pullback": ASK - 0.3 * stop_dist}, episode_id=ep)
        self.write_plan("lineup", p, SIDS[3])

    def run_(self, **envx):
        r = subprocess.run([sys.executable, "-B", str(RUNNER)], env=dict(self.env, **envx), capture_output=True, text=True, timeout=60)
        self.assertIn('"status"', r.stdout, r.stderr)
        st = json.loads((self.root / "status.json").read_text())
        p = self.root / "decisions.jsonl"
        dec = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
        return st, dec

    def requests(self):
        return sorted(x.name for x in self.files.iterdir() if x.name.startswith("ABXROS_ORDER_REQ_V1_"))


class TestJMPortalGate(Base):
    ACCT = "JM"

    def test_switch_on_with_channel_sends_one_request(self):
        self.write_ros_channel()
        self.lineup_buy(1.5)
        st, dec = self.run_()
        self.assertEqual(st["status"], "OK", st)
        self.assertTrue(st["portal_switch"]["on"])
        self.assertEqual(st["decision"], "TRADE_WHEN_SIGNAL")
        self.assertEqual(st["orders_sent"], 1, dec)
        req = self.requests(); self.assertEqual(len(req), 1)
        body = (self.files / req[0]).read_bytes().decode().split("\r\n")
        self.assertEqual(body[0], "ABXROS_ORDER_REQ_V1"); self.assertEqual(body[5], "OPEN"); self.assertEqual(body[9], "0.02")   # 5 % of 66.08 USC = 3.30 USC; $1.5 stop = 1.5 USC per 0.01
        self.assertEqual(body[-2], "END")
        st2, _ = self.run_()   # same plan never sent twice
        self.assertEqual(st2["orders_sent"], 0); self.assertEqual(len(self.requests()), 1)

    def test_desired_off_skips(self):
        self.write_ros_channel(); self.set_switch(0, 0); self.lineup_buy(1.5)
        st, dec = self.run_()
        self.assertFalse(st["portal_switch"]["on"]); self.assertEqual(st["decision"], "SKIP_PORTAL_SWITCH_OFF")
        self.assertTrue(any(x.get("reason") == "PORTAL_SWITCH_OFF_NOT_SENT" for x in dec), dec)
        self.assertEqual(self.requests(), [])

    def test_effective_off_skips(self):
        self.write_ros_channel(); self.set_switch(1, 0); self.lineup_buy(1.5)
        st, _ = self.run_()
        self.assertFalse(st["portal_switch"]["on"]); self.assertEqual(self.requests(), [])

    def test_switch_row_missing_skips(self):
        db = sqlite3.connect(str(self.d / "crm.sqlite3")); db.execute("delete from apex_trade_controls"); db.commit(); db.close()
        self.write_ros_channel(); self.lineup_buy(1.5)
        st, _ = self.run_()
        self.assertFalse(st["portal_switch"]["on"]); self.assertEqual(self.requests(), [])

    def test_kill_flag_skips(self):
        (self.files / "ABXVP_KILL_V1.txt").write_text("KILL\r\n")
        self.write_ros_channel(); self.lineup_buy(1.5)
        st, _ = self.run_()
        self.assertFalse(st["portal_switch"]["on"]); self.assertEqual(self.requests(), [])

    def test_switch_back_on_resumes_same_plan(self):
        self.write_ros_channel(); self.set_switch(0, 0); self.lineup_buy(1.5)
        self.run_()
        self.set_switch(1, 1)
        st, _ = self.run_()
        self.assertEqual(st["orders_sent"], 1); self.assertEqual(len(self.requests()), 1)

    def test_old_ea_without_channel_blocked(self):
        self.lineup_buy(1.5)
        st, dec = self.run_()
        self.assertEqual(st["decision"], "BLOCKED_EA_NO_ROS_CHANNEL")
        self.assertTrue(any(x.get("reason") == "EA_NO_ROS_CHANNEL" for x in dec), dec)
        self.assertEqual(self.requests(), [])

    def test_minlot_above_5pct_blocked(self):
        self.write_ros_channel(); self.lineup_buy(75.0)   # 66.08 USC = $0.6608; budget $0.033; 0.01 lot at $75 = 75 USC = $0.75
        st, dec = self.run_()
        self.assertAlmostEqual(st["equity_usd"], 0.6608, places=4)
        self.assertTrue(any(x.get("reason") == "JM_MINLOT_RISK_ABOVE_5PCT" for x in dec), dec)
        self.assertAlmostEqual(st["minlot_probe"]["max_stop_dist_at_minlot"], 3.30, places=2)
        self.assertEqual(self.requests(), [])

    def test_cent_conversion_20_usd_is_2000_usc(self):
        self.write_state(equity=2000.0)   # $20 = 2000 USC -> budget $1.00 -> 0.01 lot at a $75 stop ($0.75) fits
        self.write_ros_channel(); self.lineup_buy(75.0)
        st, dec = self.run_()
        self.assertAlmostEqual(st["equity_usd"], 20.0, places=4)
        s = [x for x in dec if x["decision"] == "SENT"]
        self.assertEqual(len(s), 1, dec)
        self.assertEqual(s[0]["sizing"]["volume"], 0.01)
        self.assertAlmostEqual(s[0]["sizing"]["risk"], 0.75, places=4)
        self.assertAlmostEqual(s[0]["sizing"]["budget_usd"], 1.0, places=4)

    def test_auto_lot_scales_with_equity(self):
        self.write_state(equity=100000.0)   # $1000 -> $50 budget, $20 stop = $0.20/0.01 lot -> 0.10 lot (EA max 0.10)
        self.write_ros_channel(); self.lineup_buy(20.0)
        st, dec = self.run_()
        s = [x for x in dec if x["decision"] == "SENT"]
        self.assertEqual(s[0]["sizing"]["volume"], 0.1, dec)

    def test_log_only_mode_never_writes(self):
        self.write_ros_channel(); self.lineup_buy(1.5)
        st, dec = self.run_(ROS_MODE="LOG_ONLY")
        self.assertTrue(any(x.get("decision") == "WOULD_SEND" for x in dec), dec)
        self.assertEqual(self.requests(), [])


class TestUMPortalGate(Base):
    ACCT = "UM"

    def test_portal_off_skips(self):
        self.write_ros_channel(); self.set_switch(0, 0); self.lineup_buy(1.5)
        st, _ = self.run_()
        self.assertEqual(st["decision"], "SKIP_PORTAL_SWITCH_OFF"); self.assertEqual(self.requests(), [])

    def test_minlot_within_2pct_budget_sends(self):
        self.write_ros_channel(); self.lineup_buy(1.5)    # 0.01 lot x 100 oz x 1.5 = 1.5 (<= 2 % of 94.29 = 1.89)
        st, dec = self.run_()
        self.assertEqual(st["orders_sent"], 1, dec)
        self.assertEqual(st["tick_value_source"], "CONTRACT_SIZE_USD")

    def test_no_fx_falls_back_to_1_and_blocks_above_budget(self):
        self.write_ros_channel(); self.lineup_buy(5.2)    # no EURUSD: 94.29 x 1.0 x 5 % = $4.71 < $5.20 -> HOLD
        st, dec = self.run_()
        self.assertEqual(st["fx_source"], "EURUSD_MISSING_FALLBACK_1.0")
        self.assertTrue(any(x.get("reason") == "UM_MINLOT_RISK_ABOVE_5PCT" for x in dec), dec)
        self.assertEqual(self.requests(), [])

    def test_live_eurusd_converts_equity(self):
        (self.d / "quotes.txt").write_text("ABUTRON_IC_QUOTES_V1\nIC\n-\nICMarketsSC-Demo\nEURUSD\tEURUSD\t1\t1.15990\t1.16010\n")
        self.write_ros_channel(); self.lineup_buy(5.2)    # 94.29 EUR x 1.16 = $109.38 -> budget $5.47 >= $5.20 -> 0.01 lot
        st, dec = self.run_()
        self.assertEqual(st["fx_source"], "IC_EURUSD_MID"); self.assertAlmostEqual(st["usd_per_ccy"], 1.16, places=4)
        self.assertEqual(st["orders_sent"], 1, dec)

    def test_minlot_cap_cannot_be_raised_by_env(self):
        self.write_ros_channel(); self.lineup_buy(8.0)
        st, dec = self.run_(ROS_MINLOT_MAX_PCT="50", ROS_RISK_PCT="50")
        self.assertTrue(any(x.get("reason") == "UM_MINLOT_RISK_ABOVE_5PCT" for x in dec), dec)


class TestMinLotFloor(Base):
    """David Walker 11 Dec 2026 04:32 SAST: min-lot floor (trade 0.01 when 5 % rounds below it), margin <= 50 % of free margin,
    open-risk cap bypass for the FIRST position only, block further entries while an open trade risks > 20 %."""
    ACCT = "UM"

    def fx(self):
        (self.d / "quotes.txt").write_text("ABUTRON_IC_QUOTES_V1\nIC\n-\nICMarketsSC-Demo\nEURUSD\tEURUSD\t1\t1.15990\t1.16010\n")

    def test_floor_off_still_skips(self):
        self.fx(); self.write_ros_channel(); self.lineup_buy(60.0)
        st, dec = self.run_()
        self.assertTrue(any(x.get("reason") == "UM_MINLOT_RISK_ABOVE_5PCT" for x in dec), dec)
        self.assertEqual(self.requests(), [])

    def test_floor_trades_minlot_first_position_and_logs_real_risk(self):
        self.fx(); self.write_ros_channel(); self.lineup_buy(60.0)   # $60 stop on 94.29 EUR (~$109.4): 0.01 lot = $60 = ~54.8 %
        st, dec = self.run_(ROS_MINLOT_FLOOR="1")
        s = [x for x in dec if x["decision"] == "SENT"]
        self.assertEqual(len(s), 1, dec)
        self.assertEqual(s[0]["sizing"]["volume"], 0.01)
        self.assertTrue(s[0]["sizing"]["minlot_floor"])
        self.assertTrue(s[0]["minlot_floor"]["first_position"])
        self.assertAlmostEqual(s[0]["minlot_floor"]["real_risk_pct"], 54.85, delta=0.2)
        self.assertTrue((self.root / "floor_trades.jsonl").exists())
        body = (self.files / self.requests()[0]).read_bytes().decode().split("\r\n")
        self.assertGreater(float(body[11]), 0)   # stop loss always on the order

    def test_floor_blocked_by_margin(self):
        self.fx(); self.write_state(free=10.0); self.write_ros_channel(); self.lineup_buy(60.0)   # 6.79 EUR > 50 % of 10
        st, dec = self.run_(ROS_MINLOT_FLOOR="1")
        self.assertTrue(any(x.get("reason") == "UM_FLOOR_MARGIN_ABOVE_50PCT_FREE" for x in dec), dec)
        self.assertEqual(self.requests(), [])

    def test_floor_blocks_second_while_big_trade_open(self):
        self.fx()
        self.write_ros_channel(pos=["POS\t7\tXAUUSD\t0\t3650.00\t3600.00\t3800.00\t0.01\t0.00\t7\tROSR1"])   # $50 = ~46 %
        self.lineup_buy(60.0)
        st, dec = self.run_(ROS_MINLOT_FLOOR="1")
        self.assertTrue(any(x.get("reason") == "UM_FLOOR_BLOCKED_OPEN_TRADE_STOP_RISK_OVER_20PCT" for x in dec), dec)
        self.assertEqual(self.requests(), [])

    def test_floor_never_above_100pct(self):
        self.fx(); self.write_ros_channel(); self.lineup_buy(150.0)   # $150 > the whole account
        st, dec = self.run_(ROS_MINLOT_FLOOR="1")
        self.assertTrue(any("FLOOR_MINLOT_RISK" in str(x.get("reason")) for x in dec), dec)
        self.assertEqual(self.requests(), [])

    def test_floor_respects_portal_off(self):
        self.fx(); self.set_switch(0, 0); self.write_ros_channel(); self.lineup_buy(60.0)
        st, dec = self.run_(ROS_MINLOT_FLOOR="1")
        self.assertEqual(self.requests(), [])


class TestJMFloor(Base):
    ACCT = "JM"

    def test_jm_66_usc_floor_minlot_above_100pct_skips(self):
        self.write_ros_channel(); self.lineup_buy(75.0)   # 66.08 USC = $0.66; 0.01 lot at $75 = 75 USC = 113 %
        st, dec = self.run_(ROS_MINLOT_FLOOR="1")
        self.assertTrue(any("JM_FLOOR_MINLOT_RISK_113PCT" in str(x.get("reason")) for x in dec), dec)
        self.assertEqual(self.requests(), [])

    def test_jm_floor_small_stop(self):
        self.write_state(free=66.08, mpl="365.05"); self.write_ros_channel(); self.lineup_buy(8.0)   # 8 USC = 12 % -> floor 0.01
        st, dec = self.run_(ROS_MINLOT_FLOOR="1")
        s = [x for x in dec if x["decision"] == "SENT"]
        self.assertEqual(len(s), 1, dec); self.assertTrue(s[0]["sizing"]["minlot_floor"])


@unittest.skipUnless(Path(os.environ.get("IC_RUNNER_TEST_DIR", IC_DIR), "ic_demo_runner.py").exists(), "ic runner missing")
class TestICFloorHelpers(unittest.TestCase):
    """ic_demo_runner._minlot_floor (IC demos 9839/9310)."""

    def run_snip(self, code, files):
        env = dict(os.environ, ABUTRON_IC_CID="76baf42396b16a12b3887a0b004886d6", ABUTRON_DATA_ROOT=str(files.parent / "st"),
                   PYTHONDONTWRITEBYTECODE="1", ABUTRON_SIZER_RISK_PCT="5.0")
        pre = ("import sys, json; sys.path.insert(0, %r); import ic_demo_runner as R; from pathlib import Path; R.FILES = Path(%r)\n"
               % (os.environ.get("IC_RUNNER_TEST_DIR", IC_DIR), str(files)))
        r = subprocess.run([sys.executable, "-c", pre + code], env=env, capture_output=True, text=True, timeout=60)
        return r

    def setUp(self):
        self.td = tempfile.TemporaryDirectory(); self.files = Path(self.td.name) / "Files"; self.files.mkdir()
        (self.files / "ABXVP_STATE_V1.txt").write_text("ABXVP_STATE_V1\nx\n0\n0\nMPL\tXAUUSD\t365.03\nEND\t1\n")

    def tearDown(self):
        self.td.cleanup()

    def test_floor_ok_on_42_usd(self):   # 9310-like: $42, 0.01 lot at a $30 stop = $30 = 71 %
        r = self.run_snip("print(json.dumps(R._minlot_floor({'equity': 42.06, 'margin_free': 42.06}, 'XAUUSD', 3000.0, 0.01, 0.1, 'x')))", self.files)
        out = json.loads(r.stdout.strip().splitlines()[-1]); self.assertTrue(out["minlot_floor"]); self.assertAlmostEqual(out["risk_pct"], 71.33, places=1)

    def test_floor_margin_and_cap(self):
        r = self.run_snip("""
for a, lpl in (({'equity': 42.06, 'margin_free': 5.0}, 3000.0), ({'equity': 42.06, 'margin_free': 42.06}, 8000.0)):
    try: R._minlot_floor(a, 'XAUUSD', lpl, 0.01, 0.1, 'x'); print('NO_RAISE')
    except ValueError as e: print(str(e)[:24])
""", self.files)
        self.assertIn("FLOOR_MARGIN_", r.stdout); self.assertIn("FLOOR_MINLOT_RISK_190PCT", r.stdout); self.assertNotIn("NO_RAISE", r.stdout, r.stderr)

    def test_floor_flag_default_off(self):
        r = self.run_snip("print(R._floor_on())", self.files)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "False", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=1)
