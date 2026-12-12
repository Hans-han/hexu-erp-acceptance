"""Customer logins must never inherit the internal viewer's unscoped read surface."""
import base64
import io
import os
import secrets
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
import zipfile

import server
import trade
from test_server import Browser


class PortalTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {"ERP_DEMO": "1", "ERP_DB": str(Path(root.name)/"test.db")})
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.admin = Browser()
        self.assertEqual(self.admin.call("/api/login", {"demo": True}, host="localhost")[0], 200)
        self.ids = {c["client"]: c["id"] for c in self.admin.call("/api/staff")[1]["clients"]}
        self.period = "?start=" + (trade.today() - timedelta(days=20)).isoformat()

    def create(self, name, client):
        credentials = {"username": name, "password": secrets.token_urlsafe(20)}
        status, body = self.admin.call("/api/staff/credentials", dict(
            credentials, operation="create", kind="customer", client=str(self.ids[client])))
        self.assertEqual(status, 200, body)
        browser = Browser()
        self.assertEqual(browser.call("/api/login", credentials)[1]["role"], "customer")
        self.assertEqual(browser.call("/api/session")[1]["role"], "customer")
        return browser

    def test_isolated_orders_and_statement(self):
        first = self.create("customer_a", "青禾优选")
        second = self.create("customer_b", "拾光生活社")
        server.initialize()
        for browser, client, expected, excluded in (
            (first, "青禾优选", "TEA-001", "OAT-001"),
            (second, "拾光生活社", "OAT-001", "TEA-001")
        ):
            status, report = browser.call("/api/portal"+self.period)
            self.assertEqual(status, 200, report)
            self.assertEqual(report["client_id"], self.ids[client])
            self.assertIn(expected, str(report["rows"]))
            self.assertNotIn(excluded, str(report["rows"]))
            for row in report["rows"]:
                self.assertFalse(set(row) & {"cost_cents", "ap_cents", "paid_cents", "brand", "owner"})
            statement = browser.call("/api/portal"+self.period+"&download=1")[1]
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(statement["content"]))) as book:
                sheet = book.read("xl/worksheets/sheet1.xml").decode()
            self.assertIn(expected, sheet)
            self.assertNotIn(excluded, sheet)
            self.assertNotIn("品牌约定结算", sheet)

    def test_ad_account_and_internal_boundary(self):
        browser = self.create("external", "山野研究所")
        data = browser.call("/api/portal")[1]
        self.assertEqual(data["wallet"]["balance"], 1700000)
        self.assertEqual(data["rows"], [])
        self.assertNotIn("W-4201", str(data))
        self.assertNotIn("禾木生活", str(data))
        for path in ("dashboard", "staff", "audit", "integrations", "trade/orders",
                     "ads/report", "jobs/reports", "products/items", "supplier/report"):
            self.assertEqual(browser.call("/api/"+path)[0], 403, path)
        for extra in ("?client_id=3", "?download=1&party=x", "?end=2026-03-32", "?offset=-1"):
            self.assertEqual(browser.call("/api/portal"+extra)[0], 400)
        self.assertEqual(browser.call("/api/trade/orders", {})[0], 403)
        self.assertEqual(self.admin.call("/api/portal")[0], 403)
        self.assertIn(self.admin.call("/api/staff", {"username":"external", "role":"editor"})[0], (400,403,409))
        self.assertEqual(self.admin.call("/api/staff/status", {"username":"external", "enabled":False})[0], 200)
        self.assertEqual(browser.call("/api/portal")[0], 401)

    def test_failed_binding_rolls_back_account(self):
        auth = {"username":"unknown", "password":secrets.token_urlsafe(18)}
        response = self.admin.call("/api/staff/credentials", dict(auth, operation="create",
                                                                  kind="customer", client="9999999"))
        self.assertEqual(response[0], 400)
        self.assertEqual(Browser().call("/api/login", auth)[0], 401)
