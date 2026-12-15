"""Offline MCP card queries through the production-mode WSGI application."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import jackyun_report
import mcp_oauth
import server
from test_inventory_catalog import seed
from test_server import Browser


class McpCards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = patch.dict(os.environ, ERP_DB=str(root / "db"), ERP_DEMO="0",
                         ERP_ADMIN_USER="owner", ERP_ADMIN_PASSWORD=secrets.token_urlsafe(30),
                         ERP_AGENT_FILE=str(root / "agents"), ERP_AGENT_READER="agent-ads",
                         ERP_JKY_INVENTORY_FILE=str(root / "inventory"),
                         ERP_MCP_EXTENDED="1", ERP_MCP_CARDS="1", ERP_MCP_WRITES="1")
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        with closing(server.connect()) as db, db:
            db.executemany("INSERT INTO erp_users(name,password_hash,role) VALUES(?,'unused','viewer')",
                           [(u,) for u in ("agent-ads", "agent-distribution", "restricted", "portal")])
            db.execute("INSERT INTO staff_ad_scopes SELECT id,1,1 FROM erp_users WHERE name='restricted'")
            db.execute("INSERT INTO portal_clients(client) VALUES('甲')")
            db.execute("INSERT INTO portal_users SELECT id,(SELECT MIN(id) FROM portal_clients) "
                       "FROM erp_users WHERE name='portal'")
        snap = seed(12)
        for r in snap["rows"]:
            r["goodsNo"] = "Q-TEST-734"
        jackyun_report.publish(root / "inventory", snap)
        row = dict(advertiser_id="987654321987654321", advertiser_name="合成户", company_id="51",
                   customer="测试客户甲", mismatch=False, cost_cents=105, bid_cents=99)
        days = {f"2026-10-0{d}": [row] for d in (1, 2)}
        (root / "agents").write_text(json.dumps(dict(version=1, days=days)))
        self.scopes = {"mcp:read", "mcp:extended", "mcp:write"}

    def rpc(self, user, name=None, status=200, **args):
        params = dict(name=name, arguments=args) if name else {}
        body = dict(jsonrpc="2.0", id=1, method="tools/call" if name else "tools/list", params=params)
        with patch.object(mcp_oauth, "config", return_value={"RESOURCE":"https://example.invalid/mcp"}), \
             patch.object(mcp_oauth, "identify", return_value=(user, self.scopes)), \
             patch("llm_provider.complete", side_effect=AssertionError):
            code, result = Browser().call("/mcp", body, bearer="fixture")
        self.assertEqual(code, status, result)
        if status == 200:
            return result["result"]

    def schemas(self, user):
        return {t["name"]:t["inputSchema"] for t in self.rpc(user)["tools"]}

    def test_inventory_card_page_and_legacy_isolation(self):
        user = "agent-distribution"
        fields = self.schemas(user)
        self.assertEqual(len(fields), 7)
        self.assertEqual(set(fields["get_stock"]["properties"]), {"sku", "warehouse", "format", "page_offset"})
        plain = self.rpc(user, "get_stock", sku="Q-TEST-734")
        self.assertEqual(plain["structuredContent"], {"rows": []})
        page = self.rpc(user, "get_stock", sku="Q-TEST-734", format="card", page_offset=8)
        data = page["structuredContent"]
        self.assertEqual(page["content"], [{"type":"text", "text":data["answer"]}])
        card = data["detail"]["card"]
        self.assertEqual((card["version"], card["query"]["offset"], len(card["rows"]), card["total"]),
                         (1, 8, 4, 12))
        one = self.rpc(user, "get_stock", sku="Q-TEST-734", warehouse="002", format="card")
        self.assertEqual(one["structuredContent"]["detail"]["card"]["rows"][0]["useQuantity"], 8)
        for args in [dict(warehouse="002"), dict(format="card", page_offset=True),
                     dict(format="card", page_offset=-1), dict(format="card", q="bad"),
                     dict(format="invalid"), dict(format="card", api_key="ignored")]:
            self.assertTrue(self.rpc(user,"get_stock",sku="Q-TEST-734",**args)["isError"])
        with closing(server.connect()) as db:
            traces = list(db.execute("SELECT details, object FROM erp_trace WHERE action='MCP get_stock'"))
            self.assertTrue(traces)
            self.assertNotIn("Q-TEST-734", str([tuple(r) for r in traces]))

    def test_agent_feed_filters_and_revocation(self):
        user = "agent-ads"
        fields = self.schemas(user)
        self.assertEqual(len(fields), 3)
        self.assertIn("q", fields["get_ad_report"]["properties"])
        args = dict(format="card", date="2026-10-02", start="2026-10-01", q="测试客户甲")
        result = self.rpc(user, "get_ad_report", **args)["structuredContent"]
        card = result["detail"]["card"]
        self.assertEqual(card["query"]["args"]["start"], args["start"])
        self.assertEqual(card["rows"][0]["cost_cents"], 210)
        self.assertEqual(card["rows"][0]["advertiser_id"], "987654321987654321")
        with patch.dict(os.environ, ERP_AGENT_READER="other"):
            self.assertNotIn("q", self.schemas(user)["get_ad_report"]["properties"])
            self.assertTrue(self.rpc(user, "get_ad_report", **args)["isError"])
        self.assertTrue(self.rpc("agent-distribution", "get_ad_report", **args)["isError"])
        self.assertTrue(self.rpc(user, "get_stock", format="card", sku="Q-TEST-734")["isError"])
        with closing(server.connect()) as db:
            self.assertFalse(db.execute("SELECT 1 FROM erp_trace WHERE details LIKE '%测试客户甲%'").fetchone())

    def test_explicit_scope_and_switches_required(self):
        user = "agent-distribution"
        def unavailable(status=200):
            self.assertNotIn("format", self.schemas(user)["get_stock"]["properties"])
            result = self.rpc(user, "get_stock", format="card", sku="Q-TEST-734", status=status)
            if status == 200:
                self.assertTrue(result["isError"])
        with patch.dict(os.environ):
            os.environ.pop("ERP_MCP_CARDS")
            unavailable()
        with patch.dict(os.environ, ERP_MCP_EXTENDED="0"):
            unavailable()
        self.scopes = {"mcp:read"}
        unavailable(403)
        self.scopes = None  # legacy bearer, no OAuth scope grants
        unavailable()

    def test_no_writes_or_non_agent_tools_or_restricted_users(self):
        schemas = self.schemas("owner")
        for name in ["claim_order", "set_group_quota", "list_reports", "download_report"]:
            self.assertNotIn("format", schemas[name]["properties"])
            self.assertTrue(self.rpc("owner",name,format="card")["isError"])
        self.assertIn("detail", self.rpc("owner","get_overview",format="card")["structuredContent"])
        for user in ("restricted", "portal"):
            self.rpc(user, "get_stock", format="card", sku="Q-TEST-734", status=403)
