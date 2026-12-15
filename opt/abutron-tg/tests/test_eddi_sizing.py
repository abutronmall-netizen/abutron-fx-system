import sys, os, unittest, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import eddi_sizing as S
INF = float("inf")
def sz(eq=1000.0, fx=1.0, dist=12.0, nlegs=4, plr=None, vmin=0.01, vstep=0.01, hard=1.0, free=900.0, mpl=1000.0, open_=(), **kw):
    return S.size_eddi(eq, fx, plr if plr is not None else dist * 100.0, nlegs, vmin, vstep, hard, free, mpl, list(open_), **kw)
class T(unittest.TestCase):
    def test_normal_5pct_split_over_legs(self):
        lot, legs, i = sz(eq=1144.0, dist=12.0, nlegs=4)      # budget 57.2 / (4 x 1200) = 0.0119 -> floor 0.01 x 4 legs = 48 USD (4.2 %)
        self.assertEqual((lot, legs), (0.01, 4)); self.assertAlmostEqual(i["risk_usd"], 48.0); self.assertFalse(i.get("floor"))
        lot, legs, i = sz(eq=10000.0, dist=12.0, nlegs=4)     # 500 / 4800 = 0.104 -> 0.10 x 4 = 480 (4.8 %)
        self.assertEqual((lot, legs), (0.10, 4)); self.assertLessEqual(i["risk_pct_real"], 5.0)
    def test_never_exceeds_5pct_when_not_floor(self):
        for eq in (60, 110, 250, 500, 1144, 5000, 50000):
            lot, legs, i = sz(eq=float(eq), dist=12.0, nlegs=4, mpl=1.0, free=1e9)
            if lot and not i.get("floor"): self.assertLessEqual(i["risk_usd"], 0.05 * eq + 1e-6)
    def test_cent_account(self):                                # JM: 6608 USC = 66.08 USD; plr per lot in USD = 12 x 100 = 1200 -> min lot risks 12 USD = 18 % -> floor trade
        lot, legs, i = sz(eq=66.08, fx=0.01, plr=12.0, nlegs=4, free=66.08, mpl=364.84)   # JM: 66.08 USC = 0.6608 USD; USD loss per 1.00 lot at a 12 stop = 12 x 100 USC x 0.01
        self.assertEqual((lot, legs), (0.01, 1)); self.assertTrue(i["floor"]); self.assertAlmostEqual(i["equity_usd"], 0.6608); self.assertAlmostEqual(i["risk_usd"], 0.12); self.assertAlmostEqual(i["risk_pct_real"], 18.16, 1)
        self.assertAlmostEqual(i["risk_ccy"], 12.0)             # 12 USC
    def test_eur_account_fx(self):
        lot, legs, i = sz(eq=100.0, fx=1.16, dist=12.0, nlegs=4, free=90.0, mpl=1.0)   # 116 USD, budget 5.8, min lot 12 -> floor, 10.3 %
        self.assertTrue(i["floor"]); self.assertAlmostEqual(i["equity_usd"], 116.0); self.assertAlmostEqual(i["risk_pct_real"], 10.34, 1)
        l2, g2, i2 = sz(eq=100.0, fx=1.0, dist=12.0, nlegs=4, free=90.0, mpl=1.0)      # stale fallback 1.0 -> equity understated -> never a bigger lot
        self.assertLessEqual(i2["equity_usd"], i["equity_usd"])
    def test_fx_reader(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f: f.write("EURUSD\tEURUSD\t1\t1.1600\t1.1602\nGBPUSD\tGBPUSD\t1\t1.3\t1.3\n"); p = f.name
        r, why = S.fx_usd_per_eur(p); self.assertEqual((r, why), (1.1601, "IC_EURUSD_MID"))
        self.assertEqual(S.fx_usd_per_eur(p, now=time.time() + 700), (1.0, "EURUSD_STALE_FALLBACK_1.0"))
        self.assertEqual(S.fx_usd_per_eur("/nonexistent/q")[0], 1.0)
        open(p, "w").write("EURUSD\tEURUSD\t1\t0.1\t0.1\n"); self.assertEqual(S.fx_usd_per_eur(p)[1], "EURUSD_MISSING_FALLBACK_1.0"); os.unlink(p)
    def test_legs_dropped_before_going_below_min_lot(self):
        lot, legs, i = sz(eq=600.0, dist=12.0, nlegs=4, plr=1200.0)   # budget 30 -> 2 legs of 0.01 (24 USD); not a floor
        self.assertEqual((lot, legs), (0.01, 2)); self.assertFalse(i.get("floor")); self.assertEqual(i["legs_dropped_to_fit_budget"], 2)
    def test_floor_one_leg(self):
        lot, legs, i = sz(eq=104.0, dist=12.0, nlegs=4, plr=1200.0)   # budget 5.2 < 12 -> floor, 1 leg
        self.assertEqual((lot, legs), (0.01, 1)); self.assertTrue(i["floor"]); self.assertAlmostEqual(i["risk_pct_real"], 11.54, 1)
    def test_floor_100pct_ceiling(self):
        lot, legs, i = sz(eq=10.0, dist=12.0, nlegs=4, plr=1200.0)    # min lot risks 12 USD = 120 % of 10 -> skip
        self.assertIsNone(lot); self.assertIn("FLOOR_RISK_120PCT_ABOVE_100PCT", i["skip_reason"])
        lot, legs, i = sz(eq=12.0, dist=12.0, nlegs=4, plr=1200.0, free=100.0, mpl=1.0)   # exactly 100 % -> allowed
        self.assertEqual(lot, 0.01)
    def test_floor_margin_block(self):
        lot, legs, i = sz(eq=104.0, dist=12.0, nlegs=4, plr=1200.0, free=40.0, mpl=100.0)   # need 1.00 > 50 % of 40? 1 <= 20 ok
        self.assertEqual(lot, 0.01)
        lot, legs, i = sz(eq=104.0, dist=12.0, nlegs=4, plr=1200.0, free=40.0, mpl=2500.0)  # need 25 > 20
        self.assertIsNone(lot); self.assertIn("FLOOR_MARGIN", i["skip_reason"])
        lot, legs, i = sz(eq=104.0, dist=12.0, nlegs=4, plr=1200.0, free=None, mpl=None); self.assertIsNone(lot); self.assertEqual(i["skip_reason"], "FLOOR_MARGIN_UNKNOWN")
    def test_open_trade_over_20pct_blocks(self):
        lot, legs, i = sz(eq=1000.0, open_=[250.0]); self.assertIsNone(lot); self.assertIn("OPEN_TRADE_STOP_RISK_OVER_20PCT", i["skip_reason"])
        lot, legs, i = sz(eq=1000.0, open_=[INF]); self.assertIsNone(lot)                  # no SL on an open copier ticket -> block
        lot, legs, i = sz(eq=1000.0, open_=[100.0], nlegs=1, dist=1.0, plr=100.0, mpl=1.0, free=1e6); self.assertIsNotNone(lot)   # 10 % open, not over 20 % -> allowed
    def test_first_floor_bypasses_cap_second_does_not(self):
        lot, legs, i = sz(eq=104.0, dist=12.0, nlegs=4, plr=1200.0, free=90.0, mpl=1.0)    # 11.5 % risk, fine vs 15 % cap anyway
        self.assertEqual(lot, 0.01)
        lot, legs, i = sz(eq=60.0, dist=12.0, nlegs=4, plr=1200.0, free=90.0, mpl=1.0)     # 20 % risk > 15 % cap but nothing open -> bypass
        self.assertEqual(lot, 0.01); self.assertTrue(i.get("floor_bypassed_open_risk_cap"))
        lot, legs, i = sz(eq=60.0, dist=12.0, nlegs=4, plr=1200.0, free=90.0, mpl=1.0, open_=[1.0])   # something open (0.07 %): floor may NOT bypass
        self.assertIsNone(lot); self.assertIn("FLOOR_OPEN_RISK", i["skip_reason"])
    def test_open_cap_scales_non_floor(self):
        lot, legs, i = sz(eq=10000.0, dist=12.0, nlegs=4, plr=1200.0, free=1e9, mpl=1.0, open_=[1100.0, 1100.0])   # allow 15 % = 1500 - 2200 <0 -> nothing fits
        self.assertIsNone(lot); self.assertIn("EXCEEDS_CAP", i["skip_reason"])
        lot, legs, i = sz(eq=10000.0, dist=12.0, nlegs=4, plr=1200.0, free=1e9, mpl=1.0, open_=[1000.0, 100.0])      # allow 400 -> 0.08 x 4 = 384
        self.assertEqual((lot, legs), (0.08, 4)); self.assertLessEqual(i["risk_usd"], 400.0 + 1e-6)
    def test_margin_scale_non_floor(self):
        lot, legs, i = sz(eq=10000.0, dist=12.0, nlegs=4, plr=1200.0, free=500.0, mpl=1000.0)   # 0.10 x 4 x 1000 = 400 <= 400 (80 %) fine
        self.assertEqual(lot, 0.10)
        lot, legs, i = sz(eq=10000.0, dist=12.0, nlegs=4, plr=1200.0, free=300.0, mpl=1000.0)   # budget margin 240 -> 0.06
        self.assertEqual((lot, legs), (0.06, 4))
    def test_hard_max_and_step(self):
        lot, legs, i = sz(eq=1e6, dist=2.0, nlegs=1, plr=200.0, hard=1.0, free=1e12, mpl=1.0, risk_pct=0.05, cap_pct=1.0, block_pct=1.0); self.assertEqual(lot, 1.0)
        lot, legs, i = sz(eq=2000.0, dist=12.0, nlegs=3, plr=1200.0, vstep=0.01, free=1e9, mpl=1.0); self.assertEqual(lot, 0.02)   # 100/3600=0.0277 -> 0.02
    def test_bad_inputs(self):
        self.assertIsNone(sz(eq=0.0)[0]); self.assertIsNone(sz(plr=0.0)[0]); self.assertIsNone(sz(nlegs=0)[0])
if __name__ == "__main__": unittest.main()
