import unittest, sys
sys.path.insert(0, "/opt/abutron-ultima-guard")
import ultima_guard as G
from datetime import datetime
from zoneinfo import ZoneInfo
SAST = ZoneInfo("Africa/Johannesburg")
def ms(s): return int(datetime.fromisoformat(s).replace(tzinfo=SAST).timestamp() * 1000)
ACT = ms("2026-12-10T15:30:00")
def P(t, side="BUY", vol=0.01, open_=3780.0, sl=0.0, cur=None, at="2026-12-10T15:40:00", sym="XAUUSD"):
    return dict(ticket=t, sym=sym, side=side, vol=vol, open=open_, sl=sl, tp=0.0, cur=cur if cur is not None else open_, profit=0.0, magic=0, open_ms=ms(at), ident=t, digits=2)
def D(pos, entry, at, net=0.0, side="BUY"):
    return dict(ticket=pos * 10 + (1 if entry == "IN" else 2), pos_id=pos, sym="XAUUSD", side=side, entry=entry, vol=0.01, price=3780, net=net, magic=0, time_ms=ms(at), comment="")
def S(pos=(), deals=(), eq=55.17, bal=55.17): return dict(positions=list(pos), deals=list(deals), equity=eq, balance=bal)
def act(st0=None, snap=None, now="2026-12-10T15:45:00", mode="enforce"):
    if st0 is None: st0, _, _ = G.decide(None, S(), ACT, mode)
    return G.decide(st0, snap, ms(now), mode)
def acts(a): return sorted((x["action"], x["ticket"], x["rule"]) for x in a)

class T(unittest.TestCase):
    def test_activation(self):
        st, a, ev = G.decide(None, S(bal=55.17), ACT, "enforce")
        self.assertEqual(st["day_start_balance"], 55.17); self.assertFalse(st["locked"]); self.assertEqual(a, [])
    def test_compliant_no_action(self):
        st, a, ev = act(snap=S([P(1, sl=3775.0)], [D(1, "IN", "2026-12-10T15:40:00")]))
        self.assertEqual(a, []); self.assertEqual(st["trades_today"], 1)
    def test_rule1_lot(self):
        st, a, _ = act(snap=S([P(1, vol=0.02, sl=3775)], [D(1, "IN", "2026-12-10T15:40:00")]))
        self.assertEqual(acts(a), [("CLOSE", 1, "1-lot-size")])
    def test_rule1_lot_preexisting_not_closed(self):
        st, a, _ = act(snap=S([P(1, vol=0.05, sl=3775, at="2026-12-10T15:00:00")]))
        self.assertEqual(a, [])
    def test_rule2_third_trade(self):
        ps = [P(1, sl=3775, at="2026-12-10T15:40:00"), P(2, sl=3775, at="2026-12-10T15:41:00"), P(3, sl=3775, at="2026-12-10T15:42:00")]
        st, a, _ = act(snap=S(ps)); self.assertEqual(acts(a), [("CLOSE", 3, "2-max-trades")]); self.assertEqual(st["trades_today"], 3)
    def test_rule2_counts_closed_trades(self):
        ds = [D(1, "IN", "2026-12-10T15:31:00"), D(1, "OUT", "2026-12-10T15:35:00", net=+1.0), D(2, "IN", "2026-12-10T15:36:00"), D(2, "OUT", "2026-12-10T15:38:00", net=+0.5)]
        st, a, _ = act(snap=S([P(3, sl=3775, at="2026-12-10T15:40:00")], ds + [D(3, "IN", "2026-12-10T15:40:00")]))
        self.assertEqual(acts(a), [("CLOSE", 3, "2-max-trades")]); self.assertFalse(st["locked"])
    def test_rule2_pre_activation_trades_dont_count(self):
        ds = [D(7, "IN", "2026-12-10T12:06:00"), D(7, "OUT", "2026-12-10T12:55:00", net=-9)]
        st, a, _ = act(snap=S([P(1, sl=3775), P(2, sl=3775, at="2026-12-10T15:41:00")], ds))
        self.assertEqual(a, []); self.assertFalse(st["locked"]); self.assertEqual(st["trades_today"], 2)
    def test_rule3_buy_sell_sl(self):
        st, a, _ = act(snap=S([P(1, open_=3780.12), P(2, side="SELL", open_=3790.0, at="2026-12-10T15:41:00")]))
        d = {x["ticket"]: x for x in a}
        self.assertEqual(d[1]["action"], "SETSL"); self.assertAlmostEqual(d[1]["sl"], 3775.12)
        self.assertEqual(d[2]["action"], "SETSL"); self.assertAlmostEqual(d[2]["sl"], 3795.0)
    def test_rule3_existing_sl_untouched_even_if_wide(self):
        st, a, _ = act(snap=S([P(1, open_=3780, sl=3700)])); self.assertEqual(a, [])
    def test_rule3_preexisting_gets_sl_only(self):
        st, a, _ = act(snap=S([P(1, vol=0.02, at="2026-12-10T12:00:00")]))
        self.assertEqual(acts(a), [("SETSL", 1, "3-hard-stop")])
    def test_rule3_breached_new_closes_preexisting_alerts(self):
        st, a, ev = act(snap=S([P(1, open_=3780, cur=3774), P(2, open_=3780, cur=3774, at="2026-12-10T12:00:00")]))
        self.assertEqual(acts(a), [("CLOSE", 1, "3-stop-already-hit")])
        self.assertTrue(any(e["action"] == "SL_UNPLACEABLE_PREEXISTING" for e in ev))
    def test_rule4_loss_lock_closes_later_new_only(self):
        ds = [D(1, "IN", "2026-12-10T15:31:00"), D(1, "OUT", "2026-12-10T15:35:00", net=-2.0), D(2, "IN", "2026-12-10T15:33:00"), D(3, "IN", "2026-12-10T15:40:00")]
        st, a, _ = act(snap=S([P(2, sl=3775, at="2026-12-10T15:33:00"), P(3, sl=3775, at="2026-12-10T15:40:00")], ds, eq=53.0, bal=53.17))
        self.assertTrue(st["locked"]); self.assertEqual(st["lock_reason"], "LOSING_TRADE")
        self.assertEqual(acts(a), [("CLOSE", 3, "4-day-lock")])
    def test_rule4_profit_close_no_lock(self):
        ds = [D(1, "IN", "2026-12-10T15:31:00"), D(1, "OUT", "2026-12-10T15:35:00", net=+2.0)]
        st, a, _ = act(snap=S([], ds)); self.assertFalse(st["locked"])
    def test_rule4_preactivation_loss_no_lock(self):
        ds = [D(1, "IN", "2026-12-10T13:21:00"), D(1, "OUT", "2026-12-10T15:35:00", net=-3.0)]
        st, a, _ = act(snap=S([], ds)); self.assertFalse(st["locked"])
    def test_rule4_guard_lot_close_not_a_lock(self):
        st0, _, _ = G.decide(None, S(), ACT, "enforce"); st0["guard_closed"] = [1]
        ds = [D(1, "IN", "2026-12-10T15:31:00"), D(1, "OUT", "2026-12-10T15:31:05", net=-0.3)]
        st, a, _ = act(st0, S([], ds)); self.assertFalse(st["locked"])
    def test_rule4_equity_cap_closes_open_new_not_preexisting(self):
        ps = [P(1, sl=3775, at="2026-12-10T15:40:00"), P(2, sl=3775, at="2026-12-10T10:00:00")]
        st, a, _ = act(snap=S(ps, eq=47.17, bal=55.17)); self.assertTrue(st["locked"]); self.assertEqual(st["lock_reason"], "EQUITY_CAP")
        self.assertEqual(acts(a), [("CLOSE", 1, "4-equity-cap")])
    def test_rule4_cap_boundary(self):
        st, a, _ = act(snap=S([P(1, sl=3775)], eq=47.18)); self.assertFalse(st["locked"]); self.assertEqual(a, [])
    def test_rule4_locked_persists_and_new_closed(self):
        st, _, _ = act(snap=S([], eq=47.0))
        st2, a, _ = act(st, S([P(5, sl=3775, at="2026-12-10T16:00:00")], eq=48.0), now="2026-12-10T16:00:05")
        self.assertTrue(st2["locked"]); self.assertEqual(acts(a), [("CLOSE", 5, "4-equity-cap")])
    def test_rollover_unlocks_and_resets(self):
        st, _, _ = act(snap=S([], eq=47.0))
        self.assertTrue(st["locked"])
        st2, a, ev = act(st, S([P(9, sl=3775, at="2026-12-11T08:00:00")], eq=47.0, bal=47.0), now="2026-12-11T08:00:03")
        self.assertFalse(st2["locked"]); self.assertEqual(st2["day_start_balance"], 47.0); self.assertEqual(a, [])
        self.assertEqual(st2["count_from_ms"], ms("2026-12-11T00:00:00")); self.assertEqual(st2["trades_today"], 1)
        self.assertTrue(any(e["action"] == "DAY_ROLLOVER_UNLOCK" for e in ev))
    def test_rollover_yesterdays_positions_not_counted(self):
        st, _, _ = act(snap=S([]))
        ps = [P(1, sl=3775, at="2026-12-10T22:00:00"), P(2, sl=3775, at="2026-12-10T23:00:00"), P(3, sl=3775, at="2026-12-11T09:00:00"), P(4, sl=3775, at="2026-12-11T09:05:00")]
        st2, a, _ = act(st, S(ps), now="2026-12-11T09:06:00"); self.assertEqual(a, []); self.assertEqual(st2["trades_today"], 2)
    def test_rollover_boundary_sast_not_utc(self):
        st, _, _ = act(snap=S([]))
        st2, _, ev = act(st, S([]), now="2026-12-11T01:30:00")  # 23:30 UTC on the 10th, but SAST day 11
        self.assertEqual(st2["day"], "2026-12-11")
    def test_mode_switch_reactivates(self):
        st, _, _ = G.decide(None, S(bal=55.17), ACT, "log")
        st2, a, ev = G.decide(st, S(bal=56.0), ACT + 60000, "enforce")
        self.assertEqual(st2["activation_ms"], ACT + 60000); self.assertEqual(st2["day_start_balance"], 56.0)
    def test_never_open_action(self):
        import itertools
        for vol, side, sl in itertools.product([0.01, 0.02, 0.1], ["BUY", "SELL"], [0.0, 3770.0]):
            _, a, _ = act(snap=S([P(1, side=side, vol=vol, sl=sl)]))
            self.assertTrue(all(x["action"] in ("CLOSE", "SETSL") for x in a))
    def test_parse_state(self):
        txt = "ABXUG_STATE_V1\ncid\n100\n7200\nUG_VERSION\t1\nUG_ENABLED\t0\nGUARD\tOK\nCONNECTED\t1\nTRADE_OK\t1\nCURRENCY\tEUR\nEQUITY\t55.17\nBALANCE\t55.17\nNPOS\t1\n" \
              "POS\t11\tXAUUSD\tBUY\t0.01\t3780.00\t0.00\t0.00\t3781.00\t0.50\t0\t1000\t11\t2\nDEAL\t5\t11\tXAUUSD\tBUY\tIN\t0.01\t3780.00000\t0.00\t0.00\t-0.10\t0\t1000\t\nHISTORY\tOK\nEND\t12\n"
        s = G.parse_state(txt); self.assertEqual(len(s["positions"]), 1); self.assertAlmostEqual(s["deals"][0]["net"], -0.10); self.assertTrue(s["history_ok"])
        with self.assertRaises(ValueError): G.parse_state(txt.replace("END\t12", "END\t11"))
        with self.assertRaises(ValueError): G.parse_state(txt.replace("NPOS\t1", "NPOS\t2"))
        with self.assertRaises(ValueError): G.parse_state(txt[:-10])
unittest.main(verbosity=1)
