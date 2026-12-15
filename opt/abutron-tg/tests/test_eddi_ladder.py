import sys, os, ast, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, "/opt/abutron-lot-ladder")
import eddi_sizing as S
INF = float("inf")
def lad(eq=1144.54, fx=1.0, dist=12.0, nlegs=4, plr=None, vmin=0.01, vstep=0.01, hard=1.0, free=1142.0, mpl=72.97, open_=(), **kw):
    return S.size_eddi_ladder(eq, fx, plr if plr is not None else dist * 100.0, nlegs, vmin, vstep, hard, free, mpl, list(open_), **kw)
class TL(unittest.TestCase):
    def test_9839_example(self):
        lot, legs, i = lad(); self.assertEqual((lot, legs, i["leg_lots"]), (0.03, 2, [0.03, 0.03])); self.assertAlmostEqual(i["total_lot"], 0.06); self.assertAlmostEqual(i["risk_usd"], 72.0); self.assertAlmostEqual(i["risk_pct_real"], 6.29, 1)
    def test_each_band_eddi_legs(self):
        for eq, lot, legs in ((199, 0.01, 1), (200, 0.02, 2), (999, 0.02, 2), (1000, 0.03, 2), (4999, 0.03, 2), (5000, 0.05, 3), (9999, 0.05, 3), (10000, 0.10, 4)):
            l, n, i = lad(eq=float(eq), dist=1.0, free=1e9, mpl=1.0); self.assertEqual((l, n, i["leg_lots"]), (lot, legs, [lot] * legs), eq)
    def test_fewer_tps_no_stacking(self):
        l, n, i = lad(eq=10000.0, dist=1.0, nlegs=2, free=1e9, mpl=1.0); self.assertEqual((l, n, i["leg_lots"]), (0.10, 2, [0.10, 0.10]))
        l, n, i = lad(eq=1145.0, dist=1.0, nlegs=1, free=1e9, mpl=1.0); self.assertEqual((n, i["leg_lots"]), (1, [0.03]))
    def test_small_accounts(self):
        lot, legs, i = lad(eq=42.06, free=42.06, mpl=364.83); self.assertEqual((lot, legs), (0.01, 1)); self.assertAlmostEqual(i["risk_pct_real"], 28.53, 1)
        lot, legs, i = lad(eq=102.5, fx=1.07705, free=102.5, mpl=677.5); self.assertEqual((lot, legs), (0.01, 1))
    def test_jm_cents(self):
        lot, legs, i = lad(eq=66.08, fx=0.01, plr=12.0, free=66.08, mpl=364.84); self.assertEqual((lot, legs), (0.01, 1)); self.assertAlmostEqual(i["risk_pct_real"], 18.16, 1)
        lot, legs, i = lad(eq=20000.0, fx=0.01, plr=0.12, free=20000.0, mpl=3.65); self.assertEqual((lot, legs), (0.02, 2))        # 20000 USC = $200
    def test_100pct_ceiling_drops_legs_then_skips(self):
        lot, legs, i = lad(eq=200.0, dist=150.0, free=200.0, mpl=1.0)      # 2 x 0.02 x 15000 = 600 > 200; 1 x 0.02 x 15000 = 300 > 200 -> skip
        self.assertIsNone(lot); self.assertIn("LADDER_STOP_RISK", i["skip_reason"])
        lot, legs, i = lad(eq=200.0, dist=70.0, free=200.0, mpl=1.0)       # 2 legs: 0.04 x 7000 = 280 > 200; 1 leg 0.02 x 7000 = 140 ok -> one leg, never below band lot
        self.assertEqual((lot, legs, i["leg_lots"]), (0.02, 1, [0.02])); self.assertEqual(i["legs_dropped"], 3)
        lot, legs, i = lad(eq=150.0, dist=160.0, free=150.0, mpl=1.0); self.assertIsNone(lot)       # 0.01 x 16000 = 160 > 150
    def test_margin_50pct_drops_legs(self):
        lot, legs, i = lad(eq=10000.0, dist=1.0, free=500.0, mpl=1000.0)   # 4 x 0.10 x 1000 = 400 > 250; 3 -> 300 > 250; 2 -> 200 ok
        self.assertEqual((lot, legs), (0.10, 2))
        lot, legs, i = lad(eq=10000.0, dist=1.0, free=50.0, mpl=1000.0); self.assertIsNone(lot); self.assertIn("LADDER_MARGIN", i["skip_reason"])
        lot, legs, i = lad(free=None, mpl=None); self.assertEqual(i["skip_reason"], "LADDER_MARGIN_UNKNOWN")
    def test_open_risk_100pct_total(self):
        lot, legs, i = lad(open_=[1120.0], dist=12.0); self.assertIsNone(lot); self.assertIn("LADDER_OPEN_RISK", i["skip_reason"])    # 1120 + 36 > 1144
        lot, legs, i = lad(open_=[1000.0], dist=12.0); self.assertEqual((lot, legs), (0.03, 2))                                      # 1000 + 72 = 1072 <= 1144
    def test_open_risk_drop_leg(self):
        lot, legs, i = lad(open_=[1070.0], dist=12.0)                                                                                # room 74: 2 legs = 72 ok
        self.assertEqual(legs, 2)
        lot, legs, i = lad(open_=[1090.0], dist=12.0); self.assertEqual(legs, 1)                                                      # room 54: 2 legs 72 > 54, 1 leg 36 ok
        lot, legs, i = lad(open_=[INF]); self.assertIsNone(lot); self.assertEqual(i["skip_reason"], "LADDER_OPEN_TICKET_WITHOUT_SL")
    def test_old_20pct_rule_not_applied(self):
        lot, legs, i = lad(open_=[300.0]); self.assertIsNotNone(lot)
    def test_max_clamp(self):
        lot, legs, i = lad(eq=20000.0, free=1e9, mpl=1.0, dist=1.0, hard=0.05); self.assertEqual(lot, 0.05); self.assertTrue(i["clamped_to_max"])
    def test_stale_eur_fx_never_bigger(self):
        a = lad(eq=190.0, fx=1.0, free=190.0, mpl=70.0, dist=1.0)[0]; b = lad(eq=190.0, fx=1.1, free=190.0, mpl=70.0, dist=1.0)[0]; self.assertLessEqual(a, b)
    def test_ros_ladder_size_extracted(self):
        src = open("/opt/abutron-ros-live/ros_live_runner.py").read(); tree = ast.parse(src)
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "ladder_size")
        g = {"sys": sys, "ACCT": "JM"}; exec(compile(ast.Module([fn], []), "x", "exec"), g)
        spec = dict(tick_size=0.01, tick_value_loss=1.0, volume_min=0.01, volume_step=0.01, volume_max=100.0)
        v, i = g["ladder_size"](1144.54, 3646.0, 3631.0, spec, 100.0); self.assertEqual(v, 0.03); self.assertAlmostEqual(i["risk"], 45.0); self.assertAlmostEqual(i["risk_pct"], 3.93, 1)   # $15 stop
        v, i = g["ladder_size"](1144.54, 3646.0, 3576.0, spec, 100.0); self.assertEqual(v, 0.03); self.assertAlmostEqual(i["risk"], 210.0); self.assertAlmostEqual(i["risk_pct"], 18.35, 1)  # $70 stop
        v, i = g["ladder_size"](66.08 / 100.0, 3646.0, 3634.0, dict(spec, tick_value_loss=0.01), 100.0); self.assertEqual(v, 0.01); self.assertAlmostEqual(i["risk"], 0.12)
        v, i = g["ladder_size"](150.0, 3646.0, 3486.0, spec, 100.0); self.assertIsNone(v); self.assertIn("ABOVE_100PCT", i["reason"])
        v, i = g["ladder_size"](1144.54, 3646.0, 3631.0, spec, 0.02); self.assertEqual(v, 0.02)
if __name__ == "__main__": unittest.main()
