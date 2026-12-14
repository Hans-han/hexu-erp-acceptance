"""Standalone HTTP and WSGI tests for the admin account management page and APIs."""
from contextlib import closing
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
from wsgiref.simple_server import make_server

import ads
import server
from test_server import Browser


class StaffManagementHTTPTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.admin_pw = secrets.token_urlsafe(24)
        env = patch.dict(os.environ, {
            "ERP_DB": str(Path(root.name) / "erp.sqlite3"),
            "ERP_DEMO": "0",
            "ERP_SECURE_COOKIE": "0",
            "ERP_ADMIN_USER": "root-admin",
            "ERP_ADMIN_PASSWORD": self.admin_pw,
        })
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        with closing(server.connect()) as db, db:
            ads.account(db, {"account_id": "ACC-1", "client": "测试客户", "wallet_id": "W1", "start_date": "2026-01-01"})
        self.admin = Browser()
        self.assertEqual(self.admin.call("/api/login", {"username": "root-admin", "password": self.admin_pw})[0], 200)

    def test_static_assets_and_staff_route_visibility(self):
        status, js_bytes = self.admin.call("/static/staff.js")
        self.assertEqual(status, 200)
        js = js_bytes.decode("utf-8")
        self.assertIn("岗位权限说明", js)
        self.assertIn("/api/staff/credentials", js)

        status, app_bytes = self.admin.call("/static/app.js")
        self.assertEqual(status, 200)
        app_js = app_bytes.decode("utf-8")
        self.assertIn("['staff','账号管理']", app_js)
        self.assertIn("showAdmin()", app_js)

        status, staff_body = self.admin.call("/api/staff")
        self.assertEqual(status, 200)
        self.assertEqual(staff_body["rows"][0]["name"], "root-admin")
        self.assertNotIn("password", json.dumps(staff_body))

    def test_create_edit_display_name_role_reset_status_and_session_invalidation(self):
        pw1 = secrets.token_urlsafe(20)
        pw2 = secrets.token_urlsafe(20)
        # Default create starts with minimal viewer privilege and stores display_name by user_id.
        status, body = self.admin.call("/api/staff/credentials", {
            "operation": "create", "username": "alice", "display_name": "张敏", "password": pw1,
        })
        self.assertEqual(status, 200, body)

        # Duplicate login name rejected with 409.
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "create", "username": "alice", "password": pw1,
        })[0], 409)

        # Create with explicit finance role.
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "create", "username": "bob", "display_name": "李明",
            "role": "finance", "password": pw1,
        })[0], 200)

        rows = {r["name"]: r for r in self.admin.call("/api/staff")[1]["rows"]}
        self.assertEqual((rows["alice"]["role"], rows["alice"]["display_name"]), ("viewer", "张敏"))
        self.assertEqual((rows["bob"]["role"], rows["bob"]["display_name"]), ("finance", "李明"))
        alice_uid = rows["alice"]["user_id"]

        user_browser = Browser()
        self.assertEqual(user_browser.call("/api/login", {"username": "alice", "password": pw1})[1]["role"], "viewer")
        # Viewer cannot access admin staff endpoints.
        for path in ("/api/staff", "/api/staff/ad-scope", "/api/audit"):
            self.assertEqual(user_browser.call(path)[0], 403, path)
        self.assertEqual(user_browser.call("/api/staff", {"username": "bob", "role": "viewer"})[0], 403)
        self.assertEqual(user_browser.call("/api/staff/credentials", {
            "operation": "reset", "username": "bob", "password": pw2,
        })[0], 403)
        self.assertEqual(user_browser.call("/api/staff/status", {"username": "bob", "enabled": False})[0], 403)

        # Update display_name and role -> invalidates alice's active session, preserves user_id and login name.
        self.assertEqual(self.admin.call("/api/staff", {
            "username": "alice", "display_name": "张敏（运营）", "role": "operations",
        })[0], 200)
        self.assertEqual(user_browser.call("/api/dashboard")[0], 401)
        self.assertEqual(user_browser.call("/api/login", {"username": "alice", "password": pw1})[1]["role"], "operations")
        updated_alice = next(r for r in self.admin.call("/api/staff")[1]["rows"] if r["name"] == "alice")
        self.assertEqual((updated_alice["user_id"], updated_alice["display_name"], updated_alice["role"]),
                         (alice_uid, "张敏（运营）", "operations"))

        # Reset password -> invalidates session, old password rejected, new password works.
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "reset", "username": "alice", "password": pw2,
        })[0], 200)
        self.assertEqual(user_browser.call("/api/dashboard")[0], 401)
        self.assertEqual(user_browser.call("/api/login", {"username": "alice", "password": pw1})[0], 401)
        self.assertEqual(user_browser.call("/api/login", {"username": "alice", "password": pw2})[0], 200)

        # Disable -> invalidates session & blocks login; enable -> restores login.
        self.assertEqual(self.admin.call("/api/staff/status", {"username": "alice", "enabled": False})[0], 200)
        self.assertEqual(user_browser.call("/api/dashboard")[0], 401)
        self.assertEqual(user_browser.call("/api/login", {"username": "alice", "password": pw2})[0], 401)
        self.assertEqual(self.admin.call("/api/staff/status", {"username": "alice", "enabled": True})[0], 200)
        self.assertEqual(user_browser.call("/api/login", {"username": "alice", "password": pw2})[0], 200)

        # Audit log records all lifecycle operations without leaking passwords.
        audit_text = json.dumps(self.admin.call("/api/audit")[1]["rows"], ensure_ascii=False)
        for keyword in ("新建账号 alice", "岗位 alice operations", "显示名 alice 张敏（运营）",
                        "重置密码 alice", "停用 alice", "启用 alice"):
            self.assertIn(keyword, audit_text)
        self.assertNotIn(pw1, audit_text)
        self.assertNotIn(pw2, audit_text)

    def test_security_boundaries_csrf_admin_protection_and_customer_no_promotion(self):
        pw = secrets.token_urlsafe(20)
        clients = self.admin.call("/api/staff")[1]["clients"]
        cid = clients[0]["id"]

        # Cannot create admin via web.
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "create", "username": "bad-admin", "role": "admin", "password": pw,
        })[0], 400)
        # Weak password rejected.
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "create", "username": "weak", "password": "short",
        })[0], 400)
        # Cannot reset or disable admin (self or last admin) via web.
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "reset", "username": "root-admin", "password": pw,
        })[0], 400)
        self.assertEqual(self.admin.call("/api/staff/status", {
            "username": "root-admin", "enabled": False,
        })[0], 400)
        self.assertEqual(self.admin.call("/api/staff", {
            "username": "root-admin", "role": "viewer",
        })[0], 400)

        # External customer cannot be created with internal role or promoted via direct POST.
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "create", "kind": "customer", "client": str(cid),
            "username": "cust-bad", "role": "editor", "password": pw,
        })[0], 400)
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "create", "kind": "customer", "client": str(cid),
            "username": "cust-ok", "display_name": "客户联系人", "password": pw,
        })[0], 200)
        for role in ("viewer", "operations", "finance", "editor", "admin"):
            self.assertEqual(self.admin.call("/api/staff", {
                "username": "cust-ok", "role": role,
            })[0], 400)
        # Updating customer display_name is allowed without changing role.
        self.assertEqual(self.admin.call("/api/staff", {
            "username": "cust-ok", "display_name": "新联系人",
        })[0], 200)

        # CSRF check enforced on all staff POST routes.
        self.assertEqual(self.admin.call("/api/staff", {"username": "cust-ok", "display_name": "x"}, csrf=False)[0], 403)
        self.assertEqual(self.admin.call("/api/staff/status", {"username": "cust-ok", "enabled": False}, csrf=False)[0], 403)
        self.assertEqual(self.admin.call("/api/staff/credentials", {
            "operation": "reset", "username": "cust-ok", "password": pw,
        }, csrf=False)[0], 403)
