# David Walker 11 Dec 2026: Rex / FXTV VIP 3.0 use the eddi equity ladder; other sources do not.
import os, sys, unittest
os.environ["TG_LADDER_EXTRA_SOURCES"] = "rex,fxtv_vip3"
sys.path.insert(0, "/opt/abutron-tg")
import copier as C

class LadderSources(unittest.TestCase):
    def setUp(self):
        self.orig = C.calc_lot_eddi5
        C.calc_lot_eddi5 = lambda *a, **k: ("LADDER", 0, {})
        self.o2 = C.calc_lot_v2
        C.calc_lot_v2 = lambda *a, **k: ("V2", 0, {})
        C.EDDI_LADDER = True
    def tearDown(self):
        C.calc_lot_eddi5 = self.orig; C.calc_lot_v2 = self.o2
    def go(self, src): return C.calc_lot("9839", {}, {}, "XAUUSD", 3, src=src)[0]
    def test_ladder_sources(self):
        for s in ("eddi", "rex", "fxtv_vip3"): self.assertEqual(self.go(s), "LADDER", s)
    def test_other_sources_unchanged(self):
        for s in ("pat", "unitedkings", "chartanalysis", "puprime", "fxtradingvision"): self.assertEqual(self.go(s), "V2", s)
    def test_allow_lists(self):
        for acct in ("9839", "9310", "ULTIMA", "JM"):
            os.environ["ACCT_%s_SOURCES" % acct] = "eddi,rex,fxtv_vip3"
            for s in ("eddi", "rex", "fxtv_vip3"): self.assertTrue(C.acct_source_ok(acct, s))
            for s in ("pat", "unitedkings", "chartanalysis", "puprime", "fxtradingvision"): self.assertFalse(C.acct_source_ok(acct, s), s)
    def test_rex_match_is_exact(self):
        self.assertEqual(C.REX_USERNAMES, {"rextradingsignall"}); self.assertEqual(C.REX_CHANNEL_IDS, {3910633036})
if __name__ == "__main__": unittest.main()
