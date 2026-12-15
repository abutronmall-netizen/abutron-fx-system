import unittest
import fp_feed_collect as f

class GoldOilMappingTests(unittest.TestCase):
    def setUp(self):
        self.v305={
            "XAUUSD":{"actual":"XAUUSD.r","status":"MAPPED","trade_mode":4},
            "USOIL":{"actual":"XTIUSD","status":"MAPPED","trade_mode":4},
        }
        self.base={
            "XAUUSD":{"actual":None,"status":"MISSING","trade_mode":0},
            "USOIL":{"actual":None,"status":"AMBIGUOUS","trade_mode":0},
            "EURUSD":{"actual":"EURUSD.r","status":"MAPPED","trade_mode":4},
        }

    def test_applies_unique_mode4_contracts(self):
        applied=f.apply_verified_gold_oil_mapping(self.base, self.v305)
        self.assertEqual(applied, ["XAUUSD","USOIL"])
        self.assertEqual(self.base["XAUUSD"]["actual"], "XAUUSD.r")
        self.assertEqual(self.base["USOIL"]["actual"], "XTIUSD")
        self.assertTrue(all(self.base[s]["status"]=="MAPPED" and self.base[s]["trade_mode"]==4 for s in ("XAUUSD","USOIL")))
        self.assertEqual(self.base["EURUSD"]["actual"], "EURUSD.r")

    def test_rejects_missing_or_wrong_contract(self):
        bad=dict(self.v305)
        bad["USOIL"]={"actual":None,"status":"AMBIGUOUS","trade_mode":0}
        with self.assertRaises(ValueError) as ctx:
            f.apply_verified_gold_oil_mapping(dict(self.base), bad)
        self.assertEqual(str(ctx.exception), "FP_V305_BROKER_CONTRACT_UNVERIFIED")

    def test_rejects_live_or_non_mode4(self):
        bad=dict(self.v305)
        bad["XAUUSD"]={"actual":"XAUUSD.r","status":"MAPPED","trade_mode":0}
        with self.assertRaises(ValueError):
            f.apply_verified_gold_oil_mapping(dict(self.base), bad)

if __name__=="__main__":
    unittest.main()
