"""WSGI login tests with a synthetic tenant and no outbound traffic."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import base64
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch, Mock
from urllib.parse import urlsplit, parse_qs

import feishu_sso as sso
import server


class FeishuLogin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {
            "ERP_DB": temp.name + "/erp.sqlite", "ERP_ADMIN_PASSWORD": "Example-Long-123!",
            "ERP_ADMIN_USER": "admin", "ERP_SECURE_COOKIE": "1", "ERP_DEMO": "0",
            "ERP_FEISHU_SSO_ORIGIN": "https://erp.example.org",
            "ERP_FEISHU_SSO_APP_ID": "cli_test", "ERP_FEISHU_SSO_APP_SECRET": "example-secret",
            "ERP_FEISHU_SSO_TENANT_KEY": "tenant", "ERP_FEISHU_SSO_USERS": '{"ou_test":"alice"}',
        })
        env.start()
        self.addCleanup(env.stop)
        tls = patch("feishu_sso.http.client.HTTPSConnection")
        self.tls = tls.start()
        self.addCleanup(tls.stop)
        with patch.object(server, "HASH_ROUNDS", 100):
            server.initialize()
        self.db = server.connect()
        self.addCleanup(self.db.close)
        with self.db:
            self.db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES('alice','unused','editor')")

    def request(self, path, query="", cookie="", host="erp.example.org", method="GET"):
        env = dict(PATH_INFO=path, HTTP_HOST=host, REQUEST_METHOD=method, QUERY_STRING=query,
                   HTTP_COOKIE=cookie, REMOTE_ADDR="127.0.0.1")
        start = Mock()
        body = b"".join(server.application(env, start))
        status, headers = start.call_args[0]
        if path in sso.PATHS:
            self.assertEqual(dict(headers)["Referrer-Policy"], "no-referrer")
            self.assertEqual(dict(headers)["Cache-Control"], "no-store")
        return int(status[:3]), headers, body

    def begin(self, query=""):
        status, headers, _ = self.request(sso.START, query)
        self.assertEqual(status, 303)
        location = dict(headers)["Location"]
        self.assertEqual(location.split("?")[0], sso.AUTHORIZE)
        self.params = parse_qs(urlsplit(location).query)
        self.assertEqual(self.params["redirect_uri"], ["https://erp.example.org" + sso.CALLBACK])
        self.assertEqual(self.params["target_tenant"], ["tenant"])
        cookie = dict(headers)["Set-Cookie"]
        for item in ["Secure", "HttpOnly", "SameSite=Lax"]:
            self.assertIn(item, cookie)
        self.cookie = cookie.split(";")[0]
        self.query = "state=" + self.params["state"][0] + "&code=test-private-code"

    def finish(self, uid="ou_test", tenant="tenant"):
        token, identity = Mock(status=200), Mock(status=200)
        token.read.return_value = b'{"code":0,"access_token":"test-access-token"}'
        identity.read.return_value = json.dumps(dict(code=0, data=dict(tenant_key=tenant, open_id=uid))).encode()
        self.tls.return_value.getresponse.side_effect = [token, identity]
        return self.request(sso.CALLBACK, self.query, self.cookie)

    def test_login_pkce_trace_role_and_revoke(self):
        self.begin("view=ads&date=2026-12-10&balance_date=2026-12-12&next=https://invalid.example")
        status, headers, _ = self.finish()
        self.assertEqual(status, 303)
        self.assertEqual(dict(headers)["Location"], "/#ads?date=2026-12-10&balance_date=2026-12-12")
        for call in self.tls.call_args_list:
            self.assertEqual(call[0][0], "open.feishu.cn")
        auth, info = self.tls.return_value.request.call_args_list
        self.assertEqual(auth[0], ("POST", "/open-apis/authen/v2/oauth/token"))
        verifier = json.loads(auth[1]["body"])["code_verifier"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(self.params["code_challenge"], [challenge])
        self.assertEqual(self.params["code_challenge_method"], ["S256"])
        self.assertEqual(info[0], ("GET", "/open-apis/authen/v1/user_info"))
        self.assertEqual(info[1]["headers"]["Authorization"], "Bearer test-access-token")
        sid, clear = [v for k, v in headers if k == "Set-Cookie"]
        self.assertIn("Max-Age=0", clear)
        session_cookie = sid.split(";")[0]
        session = json.loads(self.request("/api/session", cookie=session_cookie)[2])
        self.assertEqual((session["username"], session["role"]), ("alice", "editor"))
        self.assertTrue(session["csrf"])
        trace = str([tuple(r) for r in self.db.execute("SELECT * FROM erp_trace")])
        self.assertIn("飞书工作台登录", trace)
        for secret in ["test-private-code", "test-access-token", "example-secret", verifier, "ou_test"]:
            self.assertNotIn(secret, trace)
        self.assertEqual(self.finish()[0], 403)
        self.assertEqual(self.tls.call_count, 2)
        os.environ["ERP_FEISHU_SSO_USERS"] = '{"ou_other":"alice"}'
        self.assertFalse(json.loads(self.request("/api/session", cookie=session_cookie)[2])["authenticated"])
        self.assertTrue(sso.session_valid("password-session"))

    def test_bad_state_browser_expiry_and_cancellation(self):
        self.begin()
        for q, cookie in [(self.query, ""), (self.query, sso.COOKIE + "=" + "a"*43),
                          ("state=" + "a"*43 + "&code=123", self.cookie)]:
            self.assertEqual(self.request(sso.CALLBACK, q, cookie)[0], 403)
        self.assertEqual(self.request(sso.CALLBACK, self.query + "&state=a", self.cookie)[0], 400)
        self.assertEqual(self.request(sso.CALLBACK, self.query + "&error=denied", self.cookie)[0], 403)
        self.assertEqual(self.finish()[0], 403)
        self.begin()
        with self.db:
            self.db.execute("UPDATE erp_feishu_states SET expires=1")
        self.assertEqual(self.finish()[0], 403)
        self.tls.assert_not_called()

    def test_identity_and_account_boundaries(self):
        self.begin()
        self.assertEqual(self.finish(tenant="external")[0], 403)
        self.begin()
        self.assertEqual(self.finish(uid="ou_other")[0], 403)
        with self.db:
            self.db.execute("INSERT INTO erp_disabled_users SELECT id FROM erp_users WHERE name='alice'")
        self.begin()
        self.assertEqual(self.finish()[0], 403)
        with self.db:
            self.db.execute("DELETE FROM erp_disabled_users")
            self.db.execute("INSERT INTO portal_clients VALUES(1,'customer')")
            self.db.execute("INSERT INTO portal_users SELECT id,1 FROM erp_users WHERE name='alice'")
        self.begin()
        self.assertEqual(self.finish()[0], 403)
        for name in ["admin", "unregistered"]:
            os.environ["ERP_FEISHU_SSO_USERS"] = json.dumps({"ou_test": name})
            self.begin()
            self.assertEqual(self.finish()[0], 403)
        self.assertEqual(self.db.execute("SELECT count(*) FROM erp_users").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM erp_sessions").fetchone()[0], 0)

    def test_scope_configuration_and_destinations(self):
        self.assertEqual(self.request(sso.START, host="other.org")[0], 403)
        self.assertEqual(self.request(sso.START, method="POST")[0], 405)
        for query in ["view=//evil", "view=admin", "date=2026-02-29", "balance_date=today", "view=ads&view=orders"]:
            self.assertEqual(self.request(sso.START, query)[0], 400)
        for key, value in [("ERP_DEMO", "1"), ("ERP_SECURE_COOKIE", "0"), ("ERP_FEISHU_SSO_USERS", "{}"),
                           ("ERP_FEISHU_SSO_USERS", '{"ou_test":"bob","ou_test":"alice"}'),
                           ("ERP_FEISHU_SSO_APP_SECRET", ""), ("ERP_FEISHU_SSO_ORIGIN", "http://erp.example.org")]:
            with patch.dict(os.environ, {key:value}):
                self.assertEqual(self.request(sso.START)[0], 503)
        self.tls.assert_not_called()
        self.begin()
        self.assertEqual(dict(self.finish()[1])["Location"], "/#mobile")

    def test_provider_error_is_redacted_and_consumes_state(self):
        self.begin()
        self.tls.return_value.getresponse.side_effect = TimeoutError("example-secret")
        status, _, body = self.request(sso.CALLBACK, self.query, self.cookie)
        self.assertEqual(status, 502)
        self.assertNotIn(b"example-secret", body)
        self.assertEqual(self.finish()[0], 403)
        self.assertEqual(self.tls.call_count, 1)

    def test_two_callbacks_consume_one_state_once(self):
        self.begin()
        barrier = Barrier(2)

        def callback():
            barrier.wait(timeout=5)
            return self.request(sso.CALLBACK, self.query, self.cookie)[0]

        with patch.object(sso, "_identity", return_value="alice") as provider, ThreadPoolExecutor(2) as pool:
            results = [pool.submit(callback) for _ in range(2)]
            self.assertEqual(sorted(result.result() for result in results), [303, 403])
            provider.assert_called_once()
        self.assertEqual(self.db.execute("SELECT count(*) FROM erp_sessions").fetchone()[0], 1)
