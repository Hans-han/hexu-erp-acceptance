"""Local HTTP coverage for ERP summaries and Workbench credentials; no external calls."""
import base64
import contextlib
import io
import json
import os
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch
from wsgiref.simple_server import WSGIRequestHandler, make_server

import erp_cli
import feishu_bot
import jobs
import portal
import server
import trade
import workbench_mcp as mcp


class Silent(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class BusinessChannels(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.tokens = {name:secrets.token_urlsafe() for name in ("reader","demo","customer",*mcp.AGENTS)}
        settings = patch.dict(os.environ, {"ERP_DB":root.name + "/test.db", "ERP_DEMO":"1",
            "ERP_SECURE_COOKIE":"0", "ERP_MCP_USERS":json.dumps(self.tokens),
            "ERP_MCP_WRITES":"1", "ERP_MCP_EXTENDED":"1"})
        settings.start()
        self.addCleanup(settings.stop)
        server.initialize()
        with contextlib.closing(server.connect()) as db, db:
            portal.init(db)
            for name in ("reader","customer",*mcp.AGENTS):
                db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,'unused','viewer')",(name,))
            db.execute("""INSERT INTO portal_users SELECT id,(SELECT MIN(id) FROM portal_clients)
                          FROM erp_users WHERE name='customer'""")
            self.oid = db.execute("SELECT MIN(id) FROM tr_orders").fetchone()[0]
        http = make_server("127.0.0.1", 0, server.application, handler_class=Silent)
        self.addCleanup(http.server_close)
        thread = threading.Thread(target=http.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        os.environ["ERP_URL"] = f"http://127.0.0.1:{http.server_port}"
        self.client = erp_cli.Client(os.environ["ERP_URL"])

    def rpc(self, user, method="tools/list", **params):
        return self.client.request("/mcp", data={"jsonrpc":"2.0","id":1,"method":method,"params":params},
            headers={"Authorization":"Bearer " + self.tokens[user]})["result"]

    def test_roles_and_extended_tools(self):
        tools = {r["name"] for r in self.rpc("reader")["tools"]}
        self.assertTrue(set(mcp.EXTENDED) <= tools)
        self.assertNotIn("claim_order", tools)
        self.assertIn("claim_order", {r["name"] for r in self.rpc("demo")["tools"]})
        with self.assertRaisesRegex(erp_cli.ClientError, "403"):
            self.rpc("customer")
        today = trade.today().isoformat()
        for name, args in (("get_overview",{}), ("get_ad_report",dict(date=today,balance_date=today)),
                ("get_rebates",dict(date=today)), ("get_deposits",dict(date=today)),
                ("get_advances",dict(date=today)), ("list_reports",{}),
                ("get_dispatch_review",dict(order_id=self.oid)),
                ("get_supplier_bills",dict(brand="样例",as_of=today))):
            with self.subTest(name=name):
                result = self.rpc("reader","tools/call",name=name,arguments=args)
                self.assertIn("structuredContent",result)
        with contextlib.closing(server.connect()) as db, db:
            report_id = jobs.generate(db,"orders",today,today)
        report = self.rpc("reader","tools/call",name="download_report",arguments={"id":report_id})
        self.assertEqual(base64.b64decode(report["structuredContent"]["content"])[:2], b"PK")
        with patch.dict(os.environ, {"ERP_MCP_EXTENDED":"0"}):
            self.assertEqual(len(self.rpc("reader")["tools"]),4)
            self.assertTrue(self.rpc("reader","tools/call",name="get_overview")["isError"])
        with patch.dict(os.environ, {"ERP_MCP_USERS":json.dumps(dict(self.tokens, reader=self.tokens["demo"]))}):
            with self.assertRaisesRegex(erp_cli.ClientError,"503"):
                self.rpc("demo")

    def test_isolated_agents(self):
        today = trade.today().isoformat()
        ads, dist = "agent-ads", "agent-distribution"
        report = dict(date=today, balance_date=today)
        for user, good, args, bad, denied in (
            (ads, "get_ad_report", report, "get_overview", {}),
            (dist, "get_overview", {}, "get_ad_report", report)):
            init = self.rpc(user,"initialize")
            self.assertEqual(init["serverInfo"]["name"], "hexu-"+user)
            self.assertIn("只读",init["instructions"])
            names = {t["name"] for t in self.rpc(user)["tools"]}
            self.assertEqual(len(names),3 if user==ads else 7)
            self.assertIn("structuredContent", self.rpc(user,"tools/call",name=good,arguments=args))
            for tool, values in [(bad,denied),("list_reports",{}),("download_report",{"id":1}),
                                 ("get_deposits",{"date":today}),("claim_order",{"source_id":"x","group_code":"g"})]:
                self.assertNotIn(tool,names)
                r = self.rpc(user,"tools/call",name=tool,arguments=values)
                self.assertTrue(r["isError"])
                self.assertNotIn("structuredContent",r)
            self.assertFalse(mcp.tool_allowed({"name":user,"role":"admin"},"set_group_quota",None))
        with patch.dict(os.environ, {"ERP_MCP_EXTENDED":"0"}):
            self.assertEqual(self.rpc(ads)["tools"],[])
            self.assertEqual(len(self.rpc(dist)["tools"]),4)

    def test_stdio_and_bot_summaries(self):
        stream = io.StringIO('{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
                             '{"jsonrpc":"2.0","id":3,"method":"ping"}\n')
        output = io.StringIO()
        with patch.dict(os.environ, {"ERP_MCP_TOKEN":self.tokens["reader"]}):
            mcp.stdio(stream,output)
        self.assertEqual(json.loads(output.getvalue()), {"id":3,"result":{},"jsonrpc":"2.0"})
        with self.client.session(None, demo=True):
            for key, command in feishu_bot.REPORTS.items():
                self.assertEqual(feishu_bot.answer(key,None), feishu_bot.HELP)
                data = erp_cli.summary(self.client, command)
                result = feishu_bot.answer(key,lambda *_:data, reports=True)
                self.assertNotEqual(result,feishu_bot.HELP)
        self.assertEqual(feishu_bot.amount(-1), "-0.01 元")
