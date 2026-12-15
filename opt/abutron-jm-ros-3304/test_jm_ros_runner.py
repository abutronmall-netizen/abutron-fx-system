#!/usr/bin/env python3
"""Unit tests for jm_ros_runner.py (fake terminal files / CRM / plans in a temp dir; runs the real ic_demo_runner read-only)."""
import json, os, sqlite3, subprocess, sys, tempfile, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "jm_ros_runner.py"
IC_DIR = os.environ.get("JM_ROS_TEST_IC_RUNNER_DIR", "/opt/abutron-ic-demo-trading")
CID = "8fc2da24c2eca29ff1c759a6ea210c55"
SIDS = ["donchian_breakout-a26b0663:XAUUSD", "mtf_momentum-a1496e46:XAUUSD", "lineup_session-asia0712:XAUUSD", "lineup_williams-c1b:XAUUSD"]


class T(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        d = Path(self.td.name)
        self.d = d
        self.files = d / "Files"; self.files.mkdir()
        self.root = d / "state"
        (d / "allow").write_text("# test\n%s\n" % CID)
        db = sqlite3.connect(str(d / "crm.sqlite3"))
        db.executescript("""create table accounts(id integer, status text);
            create table apex_mt5_connections(id text, broker text, environment text, broker_server text, status text,
              account_reference text, worker_binding text, account_id integer);
            create table apex_trade_controls(connection_id text, desired_enabled integer, effective_enabled integer, last_error text);""")
        db.execute("insert into accounts values(1,'approved')")
        db.execute("insert into apex_mt5_connections values(?,?,?,?,?,?,?,1)", (CID, "JustMarkets", "LIVE", "JustMarkets-LIVE7", "CONNECTED", "1600073304", "w"))
        db.execute("insert into apex_trade_controls values(?,1,1,null)", (CID,))
        db.commit(); db.close()
        (self.files / "ABXJM_TRADE_BIND_V1.txt").write_text("ABXJM_TRADE_BIND_V1\n%s\n1600073304\nJustMarkets-LIVE7\nLIVE\n" % CID)
        (self.files / "ABXVP_ENABLE_V1.txt").write_text("ABXVP_ENABLE_V1\r\n")
        self.write_state()
        self.write_rs(0)
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (d / "research-os.json").write_text(json.dumps({"generated_at": now, "brokers": [{"broker": "ic_markets", "status": "OK", "symbols": []}]}))
        (d / "promoted.json").write_text(json.dumps({"strategies": [{"id": s, "status": "in_demo"} for s in SIDS]}))
        (d / "h4.json").write_text(json.dumps({"t": time.time(), "trend": 1}))
        for n in ("main", "mtf", "lineup"):
            self.write_plan(n, None)
        self.env = dict(os.environ, ABUTRON_IC_CID=CID, ABUTRON_DATA_ROOT=str(self.root), JM_ROS_FILES_DIR=str(self.files),
                        JM_ROS_CRM_DB=str(d / "crm.sqlite3"), JM_ROS_ALLOW_FILE=str(d / "allow"), JM_ROS_IC_RUNNER_DIR=IC_DIR,
                        JM_ROS_MODE="LOG_ONLY", JM_ROS_MAGIC="731306", JM_ROS_RISK_PCT="2.0", JM_ROS_MINLOT_MAX_PCT="3.0",
                        JM_ROS_MAX_OPEN="3", JM_ROS_ACCOUNT_OPEN_RISK_MAX_PCT="20", ABUTRON_ROS_PLANS=str(d / "research-os.json"),
                        ABUTRON_RC_PLANS="1", ABUTRON_RC_PLANS_FILE=str(d / "plan-main.json"), ABUTRON_RC_PROMOTED_FILE=str(d / "promoted.json"),
                        ABUTRON_RC_PLANS_EXTRA="%s,%s" % (d / "plan-mtf.json", d / "plan-lineup.json"), ABUTRON_RC_H4_TREND_FILE=str(d / "h4.json"),
                        ABUTRON_RC_ALLOW_IDS=",".join(SIDS), ABUTRON_RC_FIX_H4_IDS=SIDS[0], ABUTRON_RC_PORTFOLIO_GATE="opposite_block",
                        ABUTRON_ROS_BOOK_ON="1", ABUTRON_ROS_BOOK_SYMBOLS="NONE_PAUSED", ABUTRON_ROS_NO_FILTERS="1",
                        ABUTRON_ROS_SYMBOLS="XAUUSD.r", ABUTRON_ROS_MAX_AGE_S="1200", ABUTRON_ROS_ZONE_TOL_R="0.15", ABUTRON_ROS_MIN_CONF="0.85",
                        PYTHONDONTWRITEBYTECODE="1")

    def tearDown(self):
        self.td.cleanup()

    def write_state(self, server="JustMarkets-LIVE7", mode="LIVE", ccy="USC", equity=66.08, age=0, pos=(), bid=3660.21, ask=3660.47):
        rows = ["VERSION\tJM1.00", "VP_MAGIC_DISTINCT\t1", "ENABLED\t1", "KILLED\t0", "GUARD\tOK", "SERVER\t" + server, "TRADE_MODE\t" + mode,
                "CURRENCY\t" + ccy, "GOLD_SYMBOL\tXAUUSD.c", "TERM_TRADE_ALLOWED\t1", "ACCT_TRADE_EXPERT\t1", "EQUITY\t%.2f" % equity,
                "BALANCE\t%.2f" % equity, "MAXLOT\t1.00", "FREE_MARGIN\t%.2f" % equity, "MPL\tXAUUSD\t366.05",
                "SPEC\tXAUUSD\t2\t%.2f\t%.2f\t1.00\t0\t0\t0.01\t0.01\t1000.00\t1\t0.01000" % (bid, ask), "TICK\tXAUUSD\t0.01000\t1.00000\t1.00\tUSC"]
        rows += list(pos)
        body = "ABXVP_STATE_V1\n%s\n%d\n7200\n" % (CID, int(time.time()) - age) + "\n".join(rows) + "\nEND\t%d\n" % len(rows)
        (self.files / "ABXVP_STATE_V1.txt").write_text(body)

    def write_rs(self, n):
        (self.files / "ABXRS_STATE_V1.txt").write_text("ABXRS_STATE_V1\n%d\nGATE\tOK\nOPEN\t%d\nEND\n" % (int(time.time()), n))

    def write_plan(self, name, plan, sid=None, gen=None):
        gen = gen or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        syms = []
        if plan:
            p = dict(dict(source="research_cycle:" + sid, strategy_id=sid, status="PLAN", confidence=0.5), **plan)
            syms = [{"symbol": "XAUUSD", "plan": p}]
        (self.d / ("plan-%s.json" % name)).write_text(json.dumps({"generated_at": gen, "brokers": [{"broker": "ic_markets", "status": "OK", "symbols": syms}]}))

    def plan(self, side, entry, stop_dist, ep="ep1", **kw):
        s = 1 if side == "BUY" else -1
        p = dict(direction=side, entry=entry, stop=round(entry - s * stop_dist, 2), target=round(entry + s * 3 * stop_dist, 2),
                 stop_distance=stop_dist, entry_zone={"market": entry, "pullback": entry - s * 0.3 * stop_dist}, episode_id=ep)
        p.update(kw)
        return p

    def run_(self, **envx):
        r = subprocess.run([sys.executable, "-B", str(RUNNER)], env=dict(self.env, **envx), capture_output=True, text=True, timeout=60)
        self.assertIn('"status"', r.stdout, r.stderr)
        st = json.loads((self.root / "status.json").read_text())
        dec = []
        p = self.root / "decisions.jsonl"
        if p.exists():
            dec = [json.loads(x) for x in p.read_text().splitlines()]
        return st, dec

    def assert_no_terminal_writes(self):
        names = sorted(x.name for x in self.files.iterdir())
        self.assertEqual(names, sorted(["ABXJM_TRADE_BIND_V1.txt", "ABXVP_ENABLE_V1.txt", "ABXVP_STATE_V1.txt", "ABXRS_STATE_V1.txt"]))

    # --- guards
    def test_guard_pass_no_plans(self):
        st, dec = self.run_()
        self.assertEqual(st["status"], "OK", st)
        self.assertEqual(st["guard"], "PASS_JustMarkets-LIVE7_LIVE_3304")
        self.assertTrue(st["portal_switch"]["on"])
        self.assertEqual(st["candidates"], 0)
        self.assert_no_terminal_writes()

    def test_refuse_demo_server(self):
        self.write_state(server="JustMarkets-Demo", mode="DEMO")
        st, _ = self.run_()
        self.assertEqual((st["status"], st["reason"]), ("REFUSED", "ACCOUNT_NOT_JM_LIVE7"))

    def test_refuse_wrong_cid(self):
        st, _ = self.run_(ABUTRON_IC_CID="76baf42396b16a12b3887a0b004886d6")
        self.assertEqual((st["status"], st["reason"]), ("REFUSED", "CID_NOT_PINNED_JM_3304"))

    def test_refuse_ic_root(self):
        st, _ = self.run_(ABUTRON_DATA_ROOT="/var/lib/abutron-ic-demo-9839") if False else (None, None)
        # never point a test at a real runner dir; check the constant instead
        import importlib.util
        spec = importlib.util.spec_from_file_location("jm", str(RUNNER)); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertIn("/var/lib/abutron-ic-demo-9839", m.FORBIDDEN_ROOTS)

    def test_refuse_live_mode(self):
        st, _ = self.run_(JM_ROS_MODE="LIVE")
        self.assertEqual(st["status"], "REFUSED"); self.assertIn("NOT_IMPLEMENTED", st["reason"])

    def test_refuse_not_allowlisted(self):
        (self.d / "allow").write_text("# none\n")
        st, _ = self.run_()
        self.assertEqual(st["reason"], "JM_NOT_ALLOWLISTED")

    def test_refuse_stale_state(self):
        self.write_state(age=120)
        st, _ = self.run_()
        self.assertTrue(st["reason"].startswith("EA_STATE_STALE"), st)

    def test_refuse_crm_ic_demo(self):
        db = sqlite3.connect(str(self.d / "crm.sqlite3")); db.execute("update apex_mt5_connections set broker='IC Markets', environment='DEMO'"); db.commit(); db.close()
        st, _ = self.run_()
        self.assertEqual(st["reason"], "CRM_NOT_JM_LIVE7")

    def test_refuse_wrong_login(self):
        db = sqlite3.connect(str(self.d / "crm.sqlite3")); db.execute("update apex_mt5_connections set account_reference='1600079516'"); db.commit(); db.close()
        st, _ = self.run_()
        self.assertEqual(st["reason"], "CRM_LOGIN_NOT_3304")

    def test_switch_off_reported(self):
        (self.files / "ABXVP_ENABLE_V1.txt").unlink()
        self.write_plan("lineup", self.plan("BUY", 3660.47, 1.5), SIDS[3])
        st, dec = self.run_()
        self.assertFalse(st["portal_switch"]["on"])
        w = [x for x in dec if x["decision"] == "WOULD_SEND"]
        self.assertEqual(w[0]["reason"], "JM_LOG_ONLY_SWITCH_OFF_NOT_SENT")

    # --- sizing
    def test_typical_stop_skipped_minlot_above_3pct(self):
        self.write_plan("lineup", self.plan("BUY", 3660.47, 20.0), SIDS[3])
        st, dec = self.run_()
        h = [x for x in dec if x.get("reason") == "JM_MINLOT_RISK_ABOVE_3PCT"]
        self.assertEqual(len(h), 1, dec)
        self.assertAlmostEqual(h[0]["sizing"]["would_risk_usc"], 20.0, places=1)
        self.assertGreater(h[0]["sizing"]["would_risk_pct"], 30)
        self.assertEqual(st["would_send"], 0)
        self.assert_no_terminal_writes()

    def test_small_stop_minlot_within_3pct_would_send(self):
        self.write_plan("lineup", self.plan("BUY", 3660.47, 1.5), SIDS[3])
        st, dec = self.run_()
        w = [x for x in dec if x["decision"] == "WOULD_SEND"]
        self.assertEqual(len(w), 1, dec)
        self.assertEqual(w[0]["sizing"]["volume"], 0.01)
        self.assertAlmostEqual(w[0]["sizing"]["risk_usc"], 1.5, places=1)
        self.assertEqual(w[0]["reason"], "JM_LOG_ONLY_NOT_SENT")
        self.assertEqual(st["orders_sent"], 0)
        st2, dec2 = self.run_()   # once per plan
        self.assertEqual(st2["would_send"], 0)
        self.assertTrue(any(x.get("reason") == "ROS_ALREADY_ACTED" for x in dec2))
        self.assert_no_terminal_writes()

    def test_risk_based_2pct_big_equity(self):
        self.write_state(equity=10000.0)
        self.write_plan("lineup", self.plan("BUY", 3660.47, 20.0), SIDS[3])
        st, dec = self.run_()
        w = [x for x in dec if x["decision"] == "WOULD_SEND"]
        self.assertEqual(w[0]["sizing"]["volume"], 0.1)
        self.assertAlmostEqual(w[0]["sizing"]["risk_pct"], 2.0, places=2)

    def test_open_risk_unproven_and_cap(self):
        self.write_state(pos=["POS\t1\tXAUUSD\t0\t3650.00\t0.00\t3700.00\t0.01\t0.00\t1\tVIP"])
        self.write_plan("lineup", self.plan("BUY", 3660.47, 1.5), SIDS[3])
        st, dec = self.run_()
        self.assertTrue(any(x.get("reason") == "JM_ACCOUNT_OPEN_RISK_UNPROVEN" for x in dec), dec)
        self.write_state(pos=["POS\t1\tXAUUSD\t0\t3650.00\t3637.00\t3700.00\t0.01\t0.00\t1\tVIP"])   # 13 USC open, cap 13.2
        st, dec = self.run_()
        self.assertTrue(any(x.get("reason") == "JM_ACCOUNT_OPEN_RISK_CAP_20PCT" for x in dec), dec)

    def test_portfolio_gate_opposite_in_same_pass(self):
        self.write_plan("lineup", self.plan("BUY", 3660.47, 1.5, ep="a"), SIDS[3])
        self.write_plan("mtf", self.plan("SELL", 3660.21, 1.5, ep="b"), SIDS[1])
        st, dec = self.run_()
        self.assertEqual(st["would_send"], 1, dec)
        self.assertTrue(any(x.get("reason") == "RC_PORTFOLIO_GATE_OPPOSITE_OPEN" for x in dec), dec)

    def test_pullback_wait(self):
        self.write_plan("lineup", self.plan("BUY", 3660.47, 1.5, rc_limit=3659.0, rc_limit_expires_t=time.time() + 600), SIDS[3])
        st, dec = self.run_()
        self.assertTrue(any(x.get("reason") == "RC_LIMIT_WAIT_PULLBACK" for x in dec), dec)
        self.assertEqual(st["would_send"], 0)

    def test_not_allowlisted_strategy(self):
        self.write_plan("main", self.plan("BUY", 3660.47, 1.5), "momentum-c663cbc1:XAUUSD")
        st, dec = self.run_()
        self.assertTrue(any(x.get("reason") == "RC_STRATEGY_NOT_IN_DEMO" for x in dec), dec)

    def test_max_open_3(self):
        self.write_state(equity=100000.0)
        self.write_plan("main", self.plan("BUY", 3660.47, 1.5, ep="m"), SIDS[0])
        self.write_plan("mtf", self.plan("BUY", 3660.47, 1.5, ep="t"), SIDS[1])
        self.write_plan("lineup", self.plan("BUY", 3660.47, 1.5, ep="l"), SIDS[3])
        st, dec = self.run_(JM_ROS_MAX_OPEN="2")
        self.assertEqual(st["would_send"], 2, dec)
        self.assertTrue(any(x.get("reason") == "JM_MAX_OPEN_2" for x in dec), dec)


if __name__ == "__main__":
    unittest.main(verbosity=1)
