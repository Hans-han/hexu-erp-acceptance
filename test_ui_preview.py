"""Exercise the real WSGI gate for the private compact ERP and its bundled assets."""
import gzip
import json
import os
import re
import secrets
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin
from wsgiref.util import setup_testing_defaults

import server
from test_live_compact_ads import report, row
from test_server import Browser


ENTRY = "/api/ui-preview/"
ADS = ENTRY + "data/ads"
WEB = Path(__file__).resolve().parent / "ui-preview" / "web"


class PreviewSuite(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.feed = root / "agent.json"
        self.password = secrets.token_urlsafe(24)
        env = patch.dict(os.environ, ERP_DEMO="0", ERP_DB=str(root / "erp.sqlite3"),
                         ERP_ADMIN_USER="owner", ERP_ADMIN_PASSWORD=self.password,
                         ERP_AGENT_FILE=str(self.feed), ERP_AGENT_READER="reader",
                         ERP_GROUP_EDITOR="reader", ERP_REBATE_AGENT_ID="4",
                         ERP_JKY_FINANCE_FILE=str(root / "finance.json"))
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        with closing(server.connect()) as db, db:
            db.executemany("INSERT INTO erp_users(name,password_hash,role) "
                           "SELECT ?,password_hash,'viewer' FROM erp_users WHERE name='owner'",
                           [(name,) for name in ("reader", "other", "client", "limited")])
            db.execute("INSERT INTO portal_clients(client) VALUES('test tenant')")
            db.execute("INSERT INTO portal_users SELECT id, last_insert_rowid() "
                       "FROM erp_users WHERE name='client'")
            db.execute("INSERT INTO staff_ad_scopes SELECT id,1,1 FROM erp_users WHERE name='limited'")

    def login(self, name):
        browser = Browser()
        status, _ = browser.call("/api/login", {"username": name, "password": self.password})
        self.assertEqual(status, 200)
        return browser

    def get(self, path, browser=None, **request):
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=path, HTTP_HOST="erp.example.test", REMOTE_ADDR="127.0.0.1")
        env.update(request)
        if browser:
            env["HTTP_COOKIE"] = browser.sid
        response = {}

        def start(line, headers):
            response.update(status=int(line[:3]), headers=dict(headers))

        body = b"".join(server.application(env, start))
        return response["status"], response["headers"], body

    def resources(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        refs = re.findall(r'(?:href|src)=["\']([^"\']+\.(?:css|js))["\']', html)
        self.assertEqual({Path(ref).suffix for ref in refs}, {".js", ".css"})
        paths = {ENTRY: WEB / "index.html"}
        for ref in refs:
            path = urljoin(ENTRY, ref)
            self.assertRegex(path, r"^/api/ui-preview/assets/index-[\w-]+\.(js|css)$")
            paths[path] = WEB / path[len(ENTRY):]
        return paths

    def test_inventory_summary_compression_is_private_and_optional(self):
        import jackyun_report
        from test_inventory_catalog import seed
        path='/api/trade/stock'
        query='include_jackyun=1'
        stock=self.feed.parent/'stock.json'
        jackyun_report.publish(stock,seed(100))
        with patch.dict(os.environ,ERP_JKY_INVENTORY_FILE=str(stock)):
            viewer=self.login('reader')
            def read(browser,accept):
                return self.get(path,browser,QUERY_STRING=query,HTTP_ACCEPT_ENCODING=accept)
            self.assertEqual(read(None,'gzip')[0],401)
            status,headers,raw=read(viewer,'gzip;q=0')
            self.assertEqual(status,200)
            self.assertNotIn('Content-Encoding',headers)
            self.assertEqual(len(json.loads(raw)['jackyun']['rows']),100)
            status,headers,packed=read(viewer,'br, gzip')
            self.assertEqual(headers['Content-Encoding'],'gzip')
            self.assertIn('no-store',headers['Cache-Control'])
            self.assertIn('Cookie',headers['Vary'])
            self.assertLess(len(packed),len(raw))
            self.assertEqual(gzip.decompress(packed),raw)

    def test_anonymous_login_hint_and_protected_assets(self):
        status, headers, body = self.get(ENTRY)
        self.assertEqual(status, 401)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertRegex(body.decode(), r"""href=["']/["']""")
        self.assertIn("登录", body.decode())
        for path in self.resources():
            if path != ENTRY:
                self.assertEqual(self.get(path)[0], 401, path)

    def test_portal_and_restricted_staff_denied(self):
        for name in ("client", "limited"):
            with self.subTest(name=name):
                browser = self.login(name)
                # A configured reader must still pass the portal and account-scope checks.
                reader = name
                with patch.dict(os.environ, ERP_AGENT_READER=reader):
                    for path in self.resources():
                        self.assertEqual(self.get(path, browser)[0], 403, path)

    def test_internal_users_get_only_the_built_files(self):
        for name in ("reader", "owner"):
            browser = self.login(name)
            for path, filename in self.resources().items():
                with self.subTest(name=name, path=path):
                    status, headers, body = self.get(path, browser)
                    self.assertEqual(status, 200)
                    self.assertEqual(body, filename.read_bytes())
                    self.assertIn("no-store", headers["Cache-Control"])
                    self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
                    self.assertIn(headers["Content-Type"].split(";")[0],
                                  {".js": ("text/javascript", "application/javascript"),
                                   ".css": ("text/css",), ".html": ("text/html",)}[filename.suffix])
            if name == "reader":
                with patch.dict(os.environ, ERP_AGENT_READER="other"):
                    self.assertEqual(self.get(ADS, browser)[0], 403)

    def test_daily_data_denied_before_file_access(self):
        with patch("agent_read.load") as load:
            # The final case revokes an already logged-in reader's data access.
            for name, reader in ((None, "reader"), ("other", "reader"), ("client", "client"),
                                 ("limited", "limited"), ("reader", "other")):
                browser = self.login(name) if name else Browser()
                with self.subTest(name=name), patch.dict(os.environ, ERP_AGENT_READER=reader):
                    status, headers, body = self.get(ADS, browser)
                    self.assertEqual(status, 403 if name else 401)
                    self.assertIn("no-store", headers["Cache-Control"])
                    self.assertEqual(set(json.loads(body)), {"error"})
                    self.assertIs(browser.call("/api/session")[1]["agent_feed"], False)
            load.assert_not_called()

    def test_daily_data_is_private_minimal_and_refreshed(self):
        feed = report()
        feed["days"]["2026-07-02"] = [row(str(i + 1)) for i in range(100)]
        raw = json.dumps(feed).encode()
        self.feed.write_bytes(raw)
        for name, role in (("reader", "viewer"), ("owner", "admin")):
            with self.subTest(name=name):
                browser = self.login(name)
                status, session = browser.call("/api/session")
                self.assertEqual(status, 200)
                self.assertEqual((session["username"], session["role"]), (name, role))
                self.assertIs(session["authenticated"], True)
                self.assertIs(session["agent_feed"], True)
                self.assertIs(session["demo"], False)
                self.assertIs(session["ad_scoped"], False)
                self.assertIs(session["can_edit_groups"], name == "reader")
                self.assertIs(session["can_manage_contracts"], role == "admin")
                self.assertRegex(session["today"], r"^\d{4}-\d{2}-\d{2}$")
                status, headers, body = self.get(ADS, browser)
                self.assertEqual(status, 200)
                self.assertTrue(headers["Content-Type"].startswith("application/json"))
                self.assertIn("private", headers["Cache-Control"])
                self.assertIn("no-store", headers["Cache-Control"])
                self.assertEqual(set(headers["Vary"].split(", ")), {"Cookie", "Accept-Encoding"})
                self.assertNotIn("ETag", headers)
                self.assertNotIn("Content-Encoding", headers)
                payload = json.loads(body)
                self.assertEqual(set(payload), {"source", "days"})
                self.assertEqual(payload["source"], "qianchuan_agent")
                self.assertEqual(payload["days"]["2026-07-03"], [
                    ["9007199254740993", "广告户", "7", "甲公司", 0, False],
                    ["3", "广告户", "8", "甲公司", None, False]])
                self.assertNotIn("不得投影", body.decode())
                self.assertNotIn("bid_cents", body.decode())
                status, headers, compressed = self.get(ADS, browser, HTTP_ACCEPT_ENCODING="br, gzip")
                self.assertEqual(status, 200)
                self.assertIn("no-store", headers["Cache-Control"])
                self.assertEqual(headers["Content-Encoding"], "gzip")
                self.assertEqual(gzip.decompress(compressed), body)
                self.assertEqual(self.feed.read_bytes(), raw)
        # A freshly synchronized snapshot must replace the previous result immediately.
        self.feed.write_text(json.dumps(report()), encoding="utf-8")
        self.assertEqual(browser.call(ADS)[1]["days"]["2026-07-02"], [])

    def test_daily_data_read_only_no_query_overrides(self):
        browser = self.login("reader")
        with patch("agent_read.load") as load:
            self.assertEqual(browser.call(ADS, {"save": True})[0], 405)
            for method in ("HEAD", "PUT", "DELETE"):
                self.assertEqual(self.get(ADS, browser, REQUEST_METHOD=method)[0], 405)
            self.assertEqual(browser.call(ADS + "?agent_id=5")[0], 400)
            self.assertEqual(self.get(ADS + "/raw", browser)[0], 404)
            load.assert_not_called()
        self.assertFalse(self.feed.exists())

    def test_daily_data_unavailable_never_returns_stale_or_raw_details(self):
        browser = self.login("reader")
        invalid = report()
        invalid["days"]["2026-07-01"][0]["cost_cents"] = -1
        for contents in (None, "{", '{"version":1,"days":{}}', json.dumps(invalid),
                         json.dumps(dict(report(), agent_id=5))):
            with self.subTest(contents=contents):
                if contents is not None:
                    self.feed.write_text(contents, encoding="utf-8")
                status, headers, body = self.get(ADS, browser)
                self.assertEqual(status, 503)
                self.assertIn("no-store", headers["Cache-Control"])
                self.assertEqual(json.loads(body), {"error": "千川日报暂不可用，请检查同步情况"})

    def test_finance_read_paths_for_compact_roles(self):
        for name in ("owner", "reader"):
            browser = self.login(name)
            for kind in ("sales", "payable", "customer_balance", "supplier_balance"):
                path = "/api/trade/orders?source=jackyun&view=finance&kind=" + kind + "&q=&offset=0"
                with self.subTest(name=name, kind=kind):
                    status, data = browser.call(path)
                    self.assertEqual(status, 200)
                    self.assertEqual((data["kind"], data["state"], data["total"]), (kind, "unconfigured", None))
            day = browser.call("/api/session")[1]["today"]
            for path in ("/api/trade/settlements?side=ar", "/api/trade/settlements?side=ap",
                         "/api/ads/advances?date=" + day, "/api/ads/deposits?date=" + day,
                         "/api/credit?date=" + day):
                with self.subTest(name=name, path=path):
                    status, data = browser.call(path)
                    if name == "reader" and path.startswith("/api/credit"):
                        self.assertEqual(status, 403)
                        continue
                    self.assertEqual(status, 200)
                    self.assertIsInstance(data["rows"], list)
                    if path.startswith(("/api/credit", "/api/ads/advances")):
                        self.assertEqual(data["date"], day)

    def test_root_bookmarks_and_role_separation(self):
        for url in ("/", "/static/index.html", "/index.html"):
            status, headers, html = self.get(url)
            self.assertEqual(status, 200)
            self.assertIn("no-store", headers["Cache-Control"])
            self.assertIn(b'/static/compact-login.js', html)
            self.assertNotIn(b'/static/app.js', html)
        for name in ("compact-login.js", "compact-login.css"):
            self.assertEqual(self.get("/static/"+name)[0], 200)
        for name in ("app.js", "trade.js", "style.css"):
            self.assertEqual(self.get("/static/"+name)[0], 404)
        for name in ("reader", "owner", "other"):
            browser = self.login(name)
            status, headers, html = self.get("/", browser)
            self.assertEqual(status, 200)
            self.assertEqual(html, (WEB/"index.html").read_bytes())
            self.assertIn("no-store", headers["Cache-Control"])
            self.assertEqual(self.get("/static/index.html", browser)[2], html)
            if name == "other":
                self.assertEqual(self.get(ADS, browser)[0], 403)
                self.assertEqual(browser.call("/api/trade/orders?source=jackyun")[0], 403)
                self.assertEqual(browser.call("/api/trade/groups", {})[0], 403)
            self.assertEqual(browser.call("/api/logout", {})[0], 200)
            self.assertIn(b'/static/compact-login.js', self.get("/", browser)[2])

    def test_only_allowed_paths_resolve(self):
        browser = self.login("reader")
        for tail in ("../package.json", "src/App.jsx", "assets/../index.html",
                     "assets/../../src/model.js", "assets/index-missing.js", "package.json"):
            with self.subTest(tail=tail):
                self.assertEqual(self.get(ENTRY + tail, browser)[0], 404)
        self.assertEqual(self.get("/static/ui-preview/web/index.html")[0], 404)
        self.assertEqual(self.get("/healthz")[0], 200)
        self.assertEqual(self.get("/")[0], 200)
