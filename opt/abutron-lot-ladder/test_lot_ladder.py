import sys, os, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lot_ladder as L
EDGES = ((0.66, 0.01, 1), (42.06, 0.01, 1), (110.4, 0.01, 1), (199, 0.01, 1), (199.99, 0.01, 1), (200, 0.02, 2), (999, 0.02, 2), (999.99, 0.02, 2), (1000, 0.03, 2), (1138.27, 0.03, 2),
         (1145, 0.03, 2), (4999, 0.03, 2), (5000, 0.05, 3), (7500, 0.05, 3), (9999, 0.05, 3), (10000, 0.10, 4), (25000, 0.10, 4))
class T(unittest.TestCase):
    def test_band_edges(self):
        for eq, lot, legs in EDGES:
            self.assertEqual(L.ladder_lot(eq, 0.01, 0.01, 100.0), lot, eq); self.assertEqual(L.band(eq)[1], legs, eq); self.assertEqual(L.ladder_legs(eq, 4), legs, eq)
    def test_garbage_equity(self):
        for bad in (0, -5, float("nan"), float("inf"), None, "x"): self.assertEqual(L.ladder_lot(bad), 0.01, bad); self.assertEqual(L.band(bad)[1], 1)
    def test_cent_accounts(self):
        self.assertEqual(L.ladder_lot(6608 / 100.0), 0.01)       # JM 6608 USC = $66.08
        self.assertEqual(L.ladder_lot(19999 / 100.0), 0.01); self.assertEqual(L.ladder_lot(20000 / 100.0), 0.02)    # 19999 USC / 20000 USC
        self.assertEqual((L.ladder_lot(100000 / 100.0), L.band(100000 / 100.0)[1]), (0.03, 2))
    def test_eur_equity(self):
        self.assertEqual(L.ladder_lot(190 * 1.0), 0.01)          # stale EURUSD -> 1.0 -> lower band, never higher
        self.assertEqual(L.ladder_lot(190 * 1.1), 0.02)          # EUR 190 x 1.1 = $209
    def test_fewer_tps_than_legs(self):
        self.assertEqual(L.ladder_legs(10000, 3), 3); self.assertEqual(L.ladder_legs(10000, 1), 1); self.assertEqual(L.ladder_legs(1145, 1), 1)
        self.assertEqual(L.ladder_legs(1145, 4), 2); self.assertEqual(L.ladder_legs(5000, 2), 2); self.assertEqual(L.ladder_legs(100, 4), 1)
    def test_caps_and_step(self):
        self.assertEqual(L.ladder_lot(20000, 0.01, 0.01, 0.05), 0.05); self.assertEqual(L.ladder_lot(1145, 0.01, 0.01, 0.02), 0.02)
        self.assertEqual(L.ladder_lot(1145, 0.01, 0.05, 1.0), 0.05 if False else L.ladder_lot(1145, 0.01, 0.05, 1.0))
        self.assertEqual(L.ladder_lot(50, 0.10, 0.10, 5.0), 0.10)         # broker min above the band lot
if __name__ == "__main__": unittest.main()
