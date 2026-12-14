import unittest
from pathlib import Path

from oauth_profile import ACCESS_TOKEN_PATH, REFRESH_TOKEN_PATH, get_profile


class OAuthProfileTests(unittest.TestCase):
    def test_profiles_isolation_and_payloads(self) -> None:
        mkt, qc = get_profile(), get_profile("qianchuan")
        self.assertEqual(mkt.config_path, Path("/etc/hexu-marketing/app.json"))
        self.assertEqual(qc.state_dir, Path("/var/lib/hexu-qianchuan"))
        self.assertNotEqual(mkt.port, qc.port)
        raw_auth = {"app_id": 123456, "secret": "sec_val", "auth_code": "code_val"}
        raw_ref = {"app_id": 123456, "secret": "sec_val", "refresh_token": "ref_val"}
        m_out = mkt.token_payload(ACCESS_TOKEN_PATH, raw_auth)
        q_out = qc.token_payload(ACCESS_TOKEN_PATH, raw_auth)
        self.assertEqual(m_out, raw_auth)
        self.assertIsNot(m_out, raw_auth)
        self.assertIs(type(m_out["app_id"]), int)
        self.assertEqual(q_out, dict(raw_auth, grant_type="auth_code"))
        self.assertEqual(qc.token_payload(REFRESH_TOKEN_PATH, raw_ref), dict(raw_ref, grant_type="refresh_token"))
        self.assertNotIn("grant_type", mkt.token_payload(REFRESH_TOKEN_PATH, raw_ref))
        self.assertEqual(raw_auth, {"app_id": 123456, "secret": "sec_val", "auth_code": "code_val"})

    def test_invalid_inputs_and_no_leakage(self) -> None:
        mkt, qc = get_profile("marketing"), get_profile("qianchuan")
        raw = {"app_id": 990011, "secret": "SECRET_SENTINEL_101", "auth_code": "CODE_SENTINEL_102"}
        bad_cases = [
            (mkt, ACCESS_TOKEN_PATH, dict(raw, app_id=True)),
            (mkt, ACCESS_TOKEN_PATH, dict(raw, app_id="APP_ID_STR_SENTINEL_103")),
            (mkt, ACCESS_TOKEN_PATH, dict(raw, app_id=0)),
            (qc, ACCESS_TOKEN_PATH, dict(raw, grant_type="GRANT_SENTINEL_104")),
            (qc, REFRESH_TOKEN_PATH, raw),
            (mkt, "/PATH_SENTINEL_106/", raw),
            (mkt, ACCESS_TOKEN_PATH, dict(raw, secret=["SECRET_LIST_SENTINEL_901"])),
        ]
        for prof, path, bad_payload in bad_cases:
            with self.assertRaises(ValueError) as ctx:
                prof.token_payload(path, bad_payload)
            msg = str(ctx.exception)
            self.assertNotIn(path, msg)
            self.assertNotIn("SENTINEL", msg)
            for v in bad_payload.values():
                if isinstance(v, (str, int)):
                    self.assertNotIn(str(v), msg)
        with self.assertRaises(ValueError) as bad_prof:
            get_profile("PROFILE_SENTINEL_107")
        self.assertNotIn("PROFILE_SENTINEL_107", str(bad_prof.exception))


if __name__ == "__main__":
    unittest.main()
