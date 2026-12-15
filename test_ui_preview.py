"""Exercise the real WSGI gate for the private UI preview and its bundled assets."""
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
from test_server import Browser


ENTRY = "/api/ui-preview/"
WEB = Path(__file__).resolve().parent / "ui-preview" / "web"


class PreviewSuite(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.password = secrets.token_urlsafe(24)
        env = patch.dict(os.environ, ERP_DEMO="0", ERP_DB=str(root / "erp.sqlite3"),
                         ERP_ADMIN_USER="owner", ERP_ADMIN_PASSWORD=self.password,
                         ERP_AGENT_FILE=str(root / "agent.json"), ERP_AGENT_READER="reader")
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

    def get(self, path, browser=None):
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=path, HTTP_HOST="erp.example.test", REMOTE_ADDR="127.0.0.1")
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

    def test_anonymous_login_hint_and_protected_assets(self):
        status, headers, body = self.get(ENTRY)
        self.assertEqual(status, 401)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertRegex(body.decode(), r"""href=["']/["']""")
        self.assertIn("登录", body.decode())
        for path in self.resources():
            if path != ENTRY:
                self.assertEqual(self.get(path)[0], 401, path)

    def test_ordinary_viewer_portal_and_restricted_staff_denied(self):
        for name in ("other", "client", "limited"):
            with self.subTest(name=name):
                browser = self.login(name)
                # A configured reader must still pass the portal and account-scope checks.
                reader = "reader" if name == "other" else name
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
                    self.assertIn("connect-src 'none'", headers["Content-Security-Policy"])
                    self.assertIn(headers["Content-Type"].split(";")[0],
                                  {".js": ("text/javascript", "application/javascript"),
                                   ".css": ("text/css",), ".html": ("text/html",)}[filename.suffix])
            if name == "reader":
                with patch.dict(os.environ, ERP_AGENT_READER="other"):
                    self.assertEqual(self.get(ENTRY, browser)[0], 403)

    def test_only_allowed_paths_resolve(self):
        browser = self.login("reader")
        for tail in ("../package.json", "src/App.jsx", "assets/../index.html",
                     "assets/../../src/model.js", "assets/index-missing.js", "package.json"):
            with self.subTest(tail=tail):
                self.assertEqual(self.get(ENTRY + tail, browser)[0], 404)
        self.assertEqual(self.get("/static/ui-preview/web/index.html")[0], 404)
        self.assertEqual(self.get("/healthz")[0], 200)
        self.assertEqual(self.get("/")[0], 200)
