import sys, unittest, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import eddi_zone as Z
H = 3600
def mk(n=30, base=1000.0, t0=H * 100000, last_full=True):
    """n hourly buckets of 12 M5 bars each: bucket i has high base+i+1, low base+i (range grows up)."""
    rows = []
    for i in range(n):
        for j in range(12):
            rows.append((t0 + i * H + j * 300, base + i + 1, base + i))
    return rows, t0
class T(unittest.TestCase):
    def test_midpoint_and_sides(self):
        rows, t0 = mk(30); t = t0 + 30 * H + 60       # bars 6..29 -> lo=1006 hi=1030 mid=1018
        d = Z.zone_decision(rows, t, "SELL", 1025); self.assertEqual(d["decision"], "OK"); self.assertEqual(d["mid"], 1018.0)
        self.assertEqual(Z.zone_decision(rows, t, "SELL", 1010)["decision"], "SKIP_ZONE_DISCOUNT")
        self.assertEqual(Z.zone_decision(rows, t, "BUY", 1010)["decision"], "OK")
        self.assertEqual(Z.zone_decision(rows, t, "BUY", 1025)["decision"], "SKIP_ZONE_PREMIUM")
    def test_exact_midpoint_skips_both(self):
        rows, t0 = mk(30); t = t0 + 30 * H + 60
        self.assertEqual(Z.zone_decision(rows, t, "SELL", 1018.0)["decision"], "SKIP_ZONE_DISCOUNT")
        self.assertEqual(Z.zone_decision(rows, t, "BUY", 1018.0)["decision"], "SKIP_ZONE_PREMIUM")
    def test_only_closed_bars_used(self):
        rows, t0 = mk(30); t = t0 + 29 * H + 1800     # bucket 29 still forming at t -> excluded; window = buckets 5..28 -> lo 1005 hi 1029
        d = Z.zone_decision(rows, t, "SELL", 1020); self.assertEqual((d["lo"], d["hi"]), (1005.0, 1029.0))
    def test_no_lookahead(self):
        rows, t0 = mk(30); rows.append((t0 + 30 * H, 5000.0, 1.0))   # a later bar must not leak in
        d = Z.zone_decision(rows, t0 + 30 * H + 60, "SELL", 1025); self.assertEqual(d["hi"], 1030.0)
    def test_too_few_bars(self):
        rows, t0 = mk(10); d = Z.zone_decision(rows, t0 + 10 * H + 60, "SELL", 1005); self.assertEqual(d["decision"], "SKIP_ZONE_NO_DATA")
    def test_stale(self):
        rows, t0 = mk(30); d = Z.zone_decision(rows, t0 + 30 * H + 4 * H, "SELL", 1025); self.assertEqual(d["decision"], "SKIP_ZONE_NO_DATA"); self.assertIn("STALE", d["why"])
    def test_incomplete_last_bar(self):
        rows, t0 = mk(30); rows = [r for r in rows if not (r[0] >= t0 + 29 * H + 2700)]
        d = Z.zone_decision(rows, t0 + 30 * H + 60, "SELL", 1025); self.assertEqual(d["decision"], "SKIP_ZONE_NO_DATA")
    def test_empty_and_bad_input(self):
        self.assertEqual(Z.zone_decision([], 10**9, "SELL", 1)["decision"], "SKIP_ZONE_NO_DATA")
        rows, t0 = mk(30); self.assertEqual(Z.zone_decision(rows, t0 + 30 * H, "FLAT", 1025)["decision"], "SKIP_ZONE_NO_DATA")
        self.assertEqual(Z.zone_decision(rows, t0 + 30 * H, "SELL", None)["decision"], "SKIP_ZONE_NO_DATA")
        self.assertEqual(Z.zone_decision(None, t0, "SELL", 5)["decision"], "SKIP_ZONE_NO_DATA")
    def test_degenerate_range(self):
        rows = [(H * 100000 + i * 300, 1000.0, 1000.0) for i in range(12 * 30)]
        self.assertEqual(Z.zone_decision(rows, H * 100030 + 60, "SELL", 1000.0)["decision"], "SKIP_ZONE_NO_DATA")
    def test_unreadable_file(self):
        self.assertIsNone(Z.prepare(0, "/nonexistent/x.csv"))
    def test_read_m5_tail(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
            for i in range(100): f.write("%d,1,%d,%d,1\n" % (1000 + i * 300, 10 + i, 5 + i))
            p = f.name
        r = Z.read_m5(p); self.assertEqual(len(r), 100); self.assertEqual(r[0], (1000, 10.0, 5.0)); os.unlink(p)
        r = Z.read_m5(p.replace(".csv", ".csv")) if os.path.exists(p) else None
if __name__ == "__main__": unittest.main()
