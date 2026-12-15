import os, tempfile, time, unittest
from pathlib import Path

class OperatorAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["APEX_OPERATOR_AUTH_DIR"] = self.tmp.name
        os.environ["APEX_OPERATOR_USERS_FILE"] = str(Path(self.tmp.name) / "users.json")
        import importlib
        import apex_ui.operator_auth as opa
        importlib.reload(opa)
        self.opa = opa
        opa.ensure_dirs()
        secret = opa.random_totp_secret()
        self.secret = secret
        self.password = "<REDACTED>"
        users = {"schema":"abutron.apex.operator.users.v1","users":[
            {"username":"david","password_hash":opa.hash_password(self.password),
             "totp_secret":secret,"enabled":True,"role":"operator"}
        ]}
        Path(os.environ["APEX_OPERATOR_USERS_FILE"]).write_text(__import__("json").dumps(users))
        os.chmod(os.environ["APEX_OPERATOR_USERS_FILE"], 0o640)

    def tearDown(self):
        self.tmp.cleanup()

    def test_password_and_totp_roundtrip(self):
        self.assertTrue(self.opa.verify_password(self.password, self.opa.get_user("david")["password_hash"]))
        self.assertFalse(self.opa.verify_password("wrong", self.opa.get_user("david")["password_hash"]))
        code = self.opa.totp_code(self.secret)
        self.assertTrue(self.opa.verify_totp(self.secret, code))
        self.assertFalse(self.opa.verify_totp(self.secret, "000000"))

    def test_authenticate_and_session(self):
        ok, reason = self.opa.authenticate("david", self.password, self.opa.totp_code(self.secret), ip="203.0.113.9")
        self.assertTrue(ok, reason)
        token = self.opa.create_session("david", ip="203.0.113.9")
        sess = self.opa.touch_session(token)
        self.assertEqual(sess["user"], "david")
        self.opa.destroy_session(token)
        self.assertIsNone(self.opa.touch_session(token))

    def test_rate_limit(self):
        for _ in range(self.opa.LOGIN_MAX_FAILURES):
            ok, reason = self.opa.authenticate("david", "bad", "000000", ip="198.51.100.10")
            self.assertFalse(ok)
        ok, reason = self.opa.authenticate("david", self.password, self.opa.totp_code(self.secret), ip="198.51.100.10")
        self.assertFalse(ok)
        self.assertEqual(reason, "RATE_LIMITED")

    def test_csrf(self):
        token = self.opa.new_csrf()
        self.assertTrue(self.opa.valid_csrf(token, token))
        self.assertFalse(self.opa.valid_csrf(token, "tampered"+token[3:]))

    def test_totp_optional_blank_and_casefold(self):
        pw = "throwaway-optional-totp-test"
        users = {"schema":"abutron.apex.operator.users.v1","users":[
            {"username":"apexadmin","password_hash":self.opa.hash_password(pw),
             "totp_required":False,"enabled":True,"role":"operator"}
        ]}
        Path(os.environ["APEX_OPERATOR_USERS_FILE"]).write_text(__import__("json").dumps(users))
        os.chmod(os.environ["APEX_OPERATOR_USERS_FILE"], 0o640)
        ok, reason = self.opa.authenticate("  ApexAdmin  ", "  " + pw + "  ", "", ip="203.0.113.20")
        self.assertTrue(ok, reason)
        ok, reason = self.opa.authenticate("apexadmin", "wrong", "", ip="203.0.113.21")
        self.assertFalse(ok)
        self.assertEqual(reason, "INVALID_CREDENTIALS")
        # a TOTP-required user still needs a code
        secret = self.opa.random_totp_secret()
        users["users"].append({"username":"david","password_hash":self.opa.hash_password(self.password),
                               "totp_secret":secret,"totp_required":True,"enabled":True,"role":"operator"})
        Path(os.environ["APEX_OPERATOR_USERS_FILE"]).write_text(__import__("json").dumps(users))
        os.chmod(os.environ["APEX_OPERATOR_USERS_FILE"], 0o640)
        ok, reason = self.opa.authenticate("david", self.password, "", ip="203.0.113.22")
        self.assertFalse(ok)

if __name__ == "__main__":
    unittest.main()
