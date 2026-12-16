"""No tenant, network, model or platform credentials. CLI and stdio use one HTTP contract."""
from contextlib import closing, redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import erp_sources as sources
import jackyun_report
import jky_financial
import order_snapshot
import server
import source_access
from test_inventory_catalog import seed
from test_live_compact_ads import report
from test_order_reader import sample, reply, START, END
from test_server import Browser


def request(name, **kwargs):
    return dict(jsonrpc="2.0", id=2, method="tools/call", params=dict(name=name, arguments=kwargs))


IDENTITY = dict(authenticated=True, demo=False, role="viewer", ad_scoped=False,
                can_edit_groups=False, ai_reader=True, username="dedicated")


class ContractTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, ERP_SOURCE_USER="dedicated", ERP_URL="https://erp.example.test",
                         ERP_SOURCE_PASSWORD="stand-in", ERP_SOURCE_TOOLS="")
        env.start()
        self.addCleanup(env.stop)

    def test_principal_excludes_shared_and_privileged_accounts(self):
        who = dict(name="machine", role="viewer", ad_scoped=0)
        with patch.dict(os.environ, ERP_AI_READER="machine", ERP_AGENT_READER="employee",
                        ERP_GROUP_EDITOR="editor", ERP_AGENT_FILE="synthetic"):
            self.assertTrue(source_access.designated(who))
            self.assertTrue(source_access.reserved(dict(who, role="admin")))
            self.assertTrue(source_access.reserved(dict(who, ad_scoped=True)))
            for key, value in (("ERP_AI_READER",""), ("ERP_AGENT_READER","machine"),
                               ("ERP_GROUP_EDITOR","machine"), ("ERP_AGENT_FILE","")):
                with patch.dict(os.environ, {key: value}):
                    self.assertFalse(source_access.designated(who))
                    self.assertEqual(source_access.reserved(who), key == "ERP_AGENT_FILE")
            for row in (None, {}, dict(who, role="admin"), dict(who, name="other"),
                        dict(who, ad_scoped=True), dict(who, role="customer")):
                self.assertFalse(source_access.designated(row))

    def test_server_routes_are_closed_by_default(self):
        orders = dict(source="jackyun", q="keyword", offset="0", until="2026-01-01")
        finance = dict(source="jackyun", q="keyword", offset="0", view="finance", kind="sales")
        for path, params in [("/api/ui-preview/data/ads", {}), ("/api/session", {}),
                             ("/api/trade/stock", {"include_jackyun":"1"}),
                             ("/api/trade/orders", orders), ("/api/trade/orders", finance)]:
            self.assertTrue(source_access.permits("GET", path, params))
            self.assertFalse(source_access.permits("POST", path, params))
            self.assertFalse(source_access.permits("GET", path, dict(params, extra="1")))
        for args in ({}, dict(orders, q=" "), dict(orders, offset=0), dict(orders, offset="-1"),
                     dict(orders, source="local"), dict(orders, until="2026-02-29"),
                     dict(finance, offset="4001"), dict(finance, kind="payments"), dict(finance, view="evidence")):
            self.assertFalse(source_access.permits("GET", "/api/trade/orders", args))
        for path in ("/api/trade/groups", "/api/assistant", "/api/staff", "/api/ui-preview/", "/mcp"):
            self.assertFalse(source_access.permits("GET", path, {}))
            self.assertFalse(source_access.permits("POST", path, {}))

    def test_disabled_no_network_and_offline_catalog(self):
        with patch.object(sources, "Client") as client, redirect_stderr(StringIO()), redirect_stdout(StringIO()) as out:
            self.assertNotEqual(sources.main(["stdio"]), 0)
            self.assertEqual(sources.main(["catalog"]), 0)
            with patch.dict(os.environ, ERP_SOURCE_TOOLS="jackyun_stock"):
                self.assertNotEqual(sources.main(["jackyun_orders", "--q", "AB", "--day", "2026-01-01"]), 0)
            client.assert_not_called()
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in json.loads(out.getvalue())))

    def test_tool_scope_and_argument_checks_before_read(self):
        client = Mock()
        enabled = {"jackyun_stock", "qianchuan_daily"}
        for msg in (request("claim_order", q="x"), request("jackyun_orders", q="x", day="2026-01-01"),
                    request("jackyun_stock", q="x", path="/api/staff"), request("jackyun_stock", q="  "),
                    request("jackyun_stock", q="x", offset=False), request("jackyun_stock", q="x", offset=-1),
                    request("qianchuan_daily", day="2026-02-30", q="x"), request("jackyun_stock", q="x\n"),
                    request("jackyun_stock", q="x"*101), request([], q="x")):
            self.assertEqual(sources.rpc(msg, enabled, client)["error"]["code"], -32602)
        notification = request("jackyun_stock", q="x")
        del notification["id"]
        self.assertIsNone(sources.rpc(notification, enabled, client))
        client.request.assert_not_called()

    def test_privileges_revoked_and_errors_masked(self):
        client = Mock()
        for change in (dict(ai_reader=False), dict(can_edit_groups=True), dict(role="admin"),
                       dict(ad_scoped=True), dict(username="other"), dict(demo=True), dict(authenticated=False)):
            client.request.return_value = dict(IDENTITY, **change)
            result = sources.rpc(request("jackyun_stock", q="x"), sources.TOOLS, client)["result"]
            self.assertTrue(result["isError"])
        self.assertEqual({c.args for c in client.request.call_args_list}, {("/api/session",)})
        client.request.side_effect = sources.ClientError("private token")
        msg = sources.rpc(request("jackyun_stock", q="x"), sources.TOOLS, client)
        self.assertNotIn("private", sources.dump(msg))

    def test_retained_finance_and_invalid_data(self):
        page = dict(kind="customer_balance", state="ready", source="jackyun", offset=0, total=1,
                    limit=50, next_offset=None, observed_at="2026-01-01 00:00:00", sync_error="pending",
                    rows=[dict(company="甲", unit="乙", date="2026-01", amount_cents=-400, secret="private")])
        client = Mock()
        client.request.return_value = page
        args = dict(kind="customer_balance")
        result = sources.documents(client, args, "甲", 0)
        self.assertEqual(result["state"], "retained")
        self.assertEqual(result["rows"][0]["amount_cents"], -400)
        self.assertNotIn("private", sources.dump(result))
        for change in (dict(offset=1), dict(source="other"), dict(kind="sales"), dict(total=2),
                       dict(rows=[dict(amount_cents=True)]), dict(rows=[dict(unit={"nested": 1})])):
            client.request.return_value = dict(page, **change)
            with self.assertRaises(ValueError):
                sources.documents(client, args, "甲", 0)

    def test_inventory_lock_recheck_and_no_delta_fallback(self):
        client = Mock()
        client.request.return_value = dict(jackyun=dict(rows=[]))
        self.assertIsNone(sources.stock(client, "GO", 0)["total"])
        snapshot = seed(2)
        key = snapshot["rows"][0]["quantityId"]
        snapshot["hot_check"] = dict(state="partial", verified_ids=[key], last_verified_at={key: START})
        client.request.return_value = dict(jackyun=snapshot)
        result = sources.stock(client, "GO-", 0)
        self.assertEqual(result["lock_check"], "partial")
        self.assertTrue(result["rows"][0]["verified_this_run"])
        self.assertEqual(result["rows"][0]["last_verified_at"], START)
        self.assertFalse(result["rows"][1]["verified_this_run"])
        self.assertIsNone(result["rows"][1]["lockedQuantity"])


class SourceIntegration(unittest.TestCase):
    """Exercise authorization and each real WSGI endpoint with isolated local files."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        password = secrets.token_urlsafe(24)
        env = patch.dict(os.environ, ERP_DEMO="0", ERP_DB=str(root/"erp.db"),
                         ERP_ADMIN_USER="owner", ERP_ADMIN_PASSWORD=password, ERP_AGENT_FILE=str(root/"ads.json"),
                         ERP_AGENT_READER="staff", ERP_GROUP_EDITOR="staff", ERP_AI_READER="dedicated",
                         ERP_REBATE_AGENT_ID="4", ERP_JKY_ORDERS_FILE=str(root/"sales.sqlite3"),
                         ERP_JKY_INVENTORY_FILE=str(root/"stock.json"), ERP_JKY_FINANCE_FILE=str(root/"fin.json"),
                         ERP_SOURCE_USER="dedicated", ERP_SOURCE_PASSWORD=password,
                         ERP_SOURCE_TOOLS=",".join(sources.TOOLS), ERP_URL="https://erp.example.test")
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO erp_users(name,password_hash,role) SELECT 'dedicated',password_hash,'viewer' "
                       "FROM erp_users WHERE name='owner'")
        (root/"ads.json").write_text(json.dumps(report()))
        jackyun_report.publish(root/"stock.json", seed(51))
        order_snapshot.publish(root/"sales.sqlite3", order_snapshot.collect(START, END, lambda _: reply([sample(1)])))
        entry = dict.fromkeys(jky_financial.FIELDS)
        entry.update(company="甲公司", unit="乙单位", date="2025-01", amount_cents=-123, available_cents=0)
        (root/"fin.json").write_text(json.dumps(dict(format=jky_financial.FORMAT, observed_at="2025-02-01 11:00:00",
            sources=dict(customer_balance=dict(start="2025-01", end="2025-01", rows=[entry])))))
        self.browser = Browser()
        self.requests = []

        def local(path, *, query=None, data=None, headers=None):
            self.requests.append(("POST" if data is not None else "GET", path))
            status, result = self.browser.call(path+("?" + urlencode(query) if query else ""), data)
            if status != 200:
                raise sources.ClientError("HTTP " + str(status))
            return result

        transport = patch.object(sources.Client, "request", side_effect=local)
        transport.start()
        self.addCleanup(transport.stop)

    def login(self):
        status, info = self.browser.call("/api/login", dict(username="dedicated", password=os.environ["ERP_SOURCE_PASSWORD"]))
        self.assertEqual(status, 200)
        self.assertTrue(info["ai_reader"])
        self.assertFalse(info["agent_feed"])
        self.assertFalse(info["can_edit_groups"])

    def test_machine_session_cannot_browse_or_mutate_staff_data(self):
        self.login()
        with patch.object(server.trade, "api", side_effect=AssertionError("ERP ledger must not load")), \
             patch.object(server.center, "stock_status", side_effect=AssertionError("internal source metadata")):
            status, payload = self.browser.call("/api/trade/stock?include_jackyun=1")
            self.assertEqual(status, 200)
            self.assertEqual(set(payload), {"jackyun"})
            self.assertEqual(payload["jackyun"]["kind"], "inventory")
        for path in ("/api/ui-preview/", "/api/trade/stock", "/api/trade/orders", "/api/trade/groups",
                     "/api/trade/stock?include_jackyun=1&include_jackyun=1",
                     "/api/trade/stock?include_jackyun=1&sku=",
                     "/api/trade/orders?source=jackyun&view=evidence", "/api/assistant",
                     "/api/ads/report", "/api/integrations", "/api/reconcile", "/api/staff"):
            with self.subTest(path=path):
                self.assertEqual(self.browser.call(path)[0], 403)
        for path in ("/api/trade/groups", "/api/trade/window", "/api/trade/items", "/api/assistant"):
            with self.subTest(path=path):
                self.assertEqual(self.browser.call(path, {})[0], 403)
        self.assertEqual(self.browser.call("/api/logout", {})[0], 200)

    def test_dedicated_identity_cannot_use_general_http_mcp(self):
        token = secrets.token_urlsafe(32)
        with patch("mcp_oauth.config", return_value=None), \
             patch.dict(os.environ, ERP_MCP_USERS=json.dumps({"dedicated": token})):
            payload = dict(jsonrpc="2.0", id=1, method="tools/list")
            self.assertEqual(self.browser.call("/mcp", payload, bearer=token)[0], 403)

    def test_lost_source_or_role_never_falls_back_to_staff(self):
        self.login()
        with patch.dict(os.environ, ERP_AGENT_FILE=""):
            self.assertFalse(self.browser.call("/api/session")[1]["ai_reader"])
            self.assertEqual(self.browser.call("/api/trade/stock?include_jackyun=1")[0], 403)
            self.assertEqual(self.browser.call("/api/trade/groups")[0], 403)
        with closing(server.connect()) as db, db:
            db.execute("UPDATE erp_users SET role='admin' WHERE name='dedicated'")
        self.assertFalse(self.browser.call("/api/session")[1]["ai_reader"])
        for path in ("/api/ui-preview/", "/api/ui-preview/data/ads", "/api/trade/groups",
                     "/api/staff", "/api/trade/stock?include_jackyun=1"):
            self.assertEqual(self.browser.call(path)[0], 403, path)
        self.assertEqual(self.browser.call("/api/logout", {})[0], 200)

    def test_cli_mcp_same_data_and_only_login_logout_posts(self):
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(sources.main(["qianchuan_daily", "--day", "2026-07-03", "--q", "甲公司"]), 0)
        daily = json.loads(out.getvalue())
        self.assertEqual([r["cost_cents"] for r in daily["rows"]], [0, None])
        self.assertEqual(daily["state"], "partial")
        messages = [
            dict(jsonrpc="2.0", method="initialize", id=1),
            dict(jsonrpc="2.0", method="notifications/initialized"),
            dict(jsonrpc="2.0", method="tools/list", id=2),
            request("qianchuan_daily", day="2026-07-03", q="甲公司"),
            request("qianchuan_daily", day="2026-07-02", q="甲公司"),
            request("jackyun_stock", q="GO-"),
            request("jackyun_stock", q="GO-", offset=50),
            request("jackyun_orders", day="2026-12-14", q="JK-00001"),
            request("jackyun_finance", kind="customer_balance", q="乙单位"),
            request("jackyun_finance", kind="supplier_balance", q="乙单位"),
        ]
        stdin = StringIO("\n".join(map(sources.dump, messages)))
        with patch("sys.stdin", stdin), redirect_stdout(StringIO()) as out:
            self.assertEqual(sources.main(["stdio"]), 0)
        response = out.getvalue()
        for secret in ("PRIVATE", "excluded\"", "line_id", "internal_detail", "csrf", os.environ["ERP_SOURCE_PASSWORD"]):
            self.assertNotIn(secret, response)
        results = [json.loads(line)["result"] for line in response.splitlines()]
        self.assertEqual(results[0]["protocolVersion"], sources.VERSION)
        self.assertEqual({t["name"] for t in results[1]["tools"]}, set(sources.TOOLS))
        same, missing, stock, last, orders, balance, absent = [r["structuredContent"] for r in results[2:]]
        self.assertEqual(daily, same)
        self.assertEqual((missing["state"], missing["total"]), ("missing", None))
        self.assertEqual((stock["next_offset"], len(last["rows"])), (50, 1))
        self.assertEqual(orders["rows"][0]["amount_cents"], 1829)
        self.assertIsNone(orders["rows"][0]["sale_cents"])
        self.assertEqual(balance["rows"][0]["amount_cents"], -123)
        self.assertEqual(balance["rows"][0]["available_cents"], 0)
        self.assertIsNone(absent["total"])
        self.assertEqual([url for method, url in self.requests if method == "POST"], ["/api/login", "/api/logout"]*2)
        with closing(server.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM erp_sessions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
