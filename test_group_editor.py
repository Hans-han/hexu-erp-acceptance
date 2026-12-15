import contextlib
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server
from test_server import Browser


class GroupEditorSuite(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        root = Path(self.root.name)
        self.agent_file = root / "agent.json"
        self.agent_file.write_text("{}", encoding="utf-8")
        self.pw = secrets.token_urlsafe(24)
        env = patch.dict(
            os.environ,
            {
                "ERP_DB": str(root / "erp.sqlite3"),
                "ERP_DEMO": "0",
                "ERP_ADMIN_USER": "test-owner",
                "ERP_ADMIN_PASSWORD": self.pw,
                "ERP_AGENT_FILE": str(self.agent_file),
                "ERP_AGENT_READER": "group-editor",
                "ERP_GROUP_EDITOR": "group-editor",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        with contextlib.closing(server.connect()) as db, db:
            for name, role in (("group-editor", "viewer"), ("other-viewer", "viewer"), ("finance-user", "editor")):
                db.execute(
                    "INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,?)",
                    (name, server.hash_password(self.pw), role),
                )

            db.execute("INSERT INTO erp_job_roles(user_id,job) SELECT id,'finance' FROM erp_users WHERE name='finance-user'")

    def login(self, username):
        browser = Browser()
        code, body = browser.call("/api/login", {"username": username, "password": self.pw})
        self.assertEqual(code, 200, body)
        return browser

    def session_of(self, browser):
        code, body = browser.call("/api/session")
        self.assertEqual(code, 200, body)
        return body["session"] if isinstance(body.get("session"), dict) else body

    def assert_group_writes_forbidden(self, browser):
        for path in ("/api/trade/groups", "/api/trade/window", "/api/trade/items"):
            self.assertEqual(browser.call(path, {})[0], 403, path)

    def test_bound_group_readback_rejects_stale_swapped_barcode(self):
        import inventory_catalog
        import jackyun_report
        from test_inventory_catalog import item, START
        path = self.agent_file.with_name("inventory.json")
        env = patch.dict(os.environ, ERP_JKY_INVENTORY_FILE=str(path))
        env.start()
        self.addCleanup(env.stop)
        def upload(first, second):
            records = [item(1,4,skuBarcode=first), item(17,80,skuBarcode=second)]
            snapshot = inventory_catalog.merge_snapshot(None, dict(
                start=START, end=START, observed_at=START, rows=records))
            jackyun_report.publish(path, snapshot)
        upload("001", "002")
        b = self.login("group-editor")
        source = b.call("/api/trade/stock?include_jackyun=1")[1]["jackyun"]["rows"]
        one = next(r for r in source if r["useQuantity"] == 4)
        binding = {k:one[k] for k in ("ownerId","warehouseId","skuId","quantityId","unitName")}
        payload = dict(sku="001",name="样品",warehouse=one["warehouseName"],
                       supply_cents=200,cost_cents=100,jackyun_binding=binding)
        group = dict(name="试用",client="客户",brand="测试货主",starts_on="2026-12-01",ends_on="2026-12-03")
        self.assertEqual(b.call("/api/trade/groups",dict(group,code="T1",items=[payload]))[0],200)
        self.assertEqual(b.call("/api/trade/groups",dict(group,code="T2"))[0],200)
        for k in binding:
            invalid = dict(binding)
            invalid.pop(k)
            self.assertEqual(b.call("/api/trade/items", dict(payload, group_code="T2",jackyun_binding=invalid))[0],400)
        upload("002", "001")
        self.assertEqual(b.call("/api/trade/items",dict(payload,group_code="T2"))[0],400)
        self.assertEqual(b.call("/api/trade/items",dict(payload,group_code="T1",sku="002"))[0],400)
        rows = {r["code"]:r["items"] for r in b.call("/api/trade/groups")[1]["rows"]}
        self.assertEqual(rows["T1"][0]["jackyun_binding"],binding)
        self.assertEqual(rows["T2"],[])
        self.assertEqual(b.call("/api/trade/items",dict(payload,group_code="T2",sku="002"))[0],200)

    def test_group_editor_requires_matching_reader_agent_file_and_viewer(self):
        for path in ("/api/trade/groups", "/api/trade/window", "/api/trade/items"):
            self.assertEqual(Browser().call(path, {})[0], 401, path)

        with patch.dict(os.environ):
            os.environ.pop("ERP_GROUP_EDITOR", None)
            b = self.login("group-editor")
            self.assertIs(self.session_of(b)["can_edit_groups"], False)
            self.assert_group_writes_forbidden(b)
            self.assertEqual(b.call("/api/trade/stock")[0], 200)

        with patch.dict(os.environ, {"ERP_AGENT_READER": "other-viewer"}):
            b = self.login("group-editor")
            self.assertIs(self.session_of(b)["can_edit_groups"], False)
            self.assert_group_writes_forbidden(b)

        with patch.dict(os.environ):
            os.environ.pop("ERP_AGENT_FILE", None)
            b = self.login("group-editor")
            self.assertIs(self.session_of(b)["can_edit_groups"], False)
            self.assert_group_writes_forbidden(b)

        other = self.login("other-viewer")
        self.assertIs(self.session_of(other)["can_edit_groups"], False)
        self.assert_group_writes_forbidden(other)

    def test_group_editor_writes_csrf_isolation_and_same_session_revocation(self):
        b = self.login("group-editor")
        self.assertIs(self.session_of(b)["can_edit_groups"], True)
        self.assertEqual(b.call("/api/trade/stock")[0], 200)

        group_payload = {
            "code": "G-EDIT-1",
            "name": "编辑测试团",
            "client": "测试客户",
            "brand": "测试品牌",
            "starts_on": "2026-04-01",
            "ends_on": "2026-04-05",
        }
        window_payload = {"group_code": "G-EDIT-1", "starts_on": "2026-04-02", "ends_on": "2026-04-06"}
        item_payload = {
            "group_code": "G-EDIT-1",
            "sku": "SKU-EDIT-1",
            "name": "测试商品",
            "kind": "代发",
            "warehouse": "主仓",
            "supply_cents": 1200,
            "cost_cents": 900,
        }

        for path, payload in (
            ("/api/trade/groups", group_payload),
            ("/api/trade/window", window_payload),
            ("/api/trade/items", item_payload),
        ):
            self.assertEqual(b.call(path, payload, csrf=False)[0], 403, path)

        code, body = b.call("/api/trade/groups", group_payload)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["code"], "G-EDIT-1")

        code, body = b.call("/api/trade/window", window_payload)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["starts_at"], "2026-04-02T00:00:00")
        self.assertEqual(body["ends_at"], "2026-04-06T23:59:59")

        code, body = b.call("/api/trade/items", item_payload)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["sku"], "SKU-EDIT-1")

        with contextlib.closing(server.connect()) as db:
            self.assertEqual(
                db.execute("SELECT starts_on, ends_on FROM tr_groups WHERE code=?", ("G-EDIT-1",)).fetchone()[:],
                ("2026-04-02", "2026-04-06"),
            )
            self.assertIsNotNone(
                db.execute("SELECT 1 FROM tr_items WHERE group_code=? AND sku=?", ("G-EDIT-1", "SKU-EDIT-1")).fetchone()
            )

        for path in (
            "/api/trade/orders",
            "/api/trade/stock",
            "/api/trade/payments",
            "/api/trade/rules",
            "/api/rebate-contracts",
        ):
            self.assertEqual(b.call(path, {})[0], 403, path)
        self.assertEqual(b.call("/api/rebate-contracts")[0], 403)

        with patch.dict(os.environ):
            os.environ.pop("ERP_GROUP_EDITOR", None)
            self.assertIs(self.session_of(b)["can_edit_groups"], False)
            self.assertEqual(b.call("/api/trade/groups", dict(group_payload, code="G-EDIT-2"))[0], 403)
            self.assertEqual(b.call("/api/trade/window", window_payload)[0], 403)
            self.assertEqual(b.call("/api/trade/items", dict(item_payload, sku="SKU-EDIT-2"))[0], 403)
            self.assertEqual(b.call("/api/trade/stock")[0], 200)

    def test_stock_question_only_reads_current_authorized_snapshot(self):
        import jackyun_report
        from test_inventory_catalog import item, seed
        b = self.login("group-editor")
        catalog = self.agent_file.with_name("stock.json")
        snap = seed(1)
        snap["rows"] = [item(0,-3,currentQuantity="12.5",warehouseName="测试仓",unitName="组")]
        jackyun_report.publish(catalog, snap)
        def ask(text):
            code, value = b.call("/api/assistant", dict(agent="distribution", model="builtin",
                messages=[dict(role="user",content=text)]))
            self.assertEqual(code,200,value)
            return value["answer"]
        with patch.dict(os.environ,ERP_JKY_INVENTORY_FILE=str(catalog)), patch(
                "llm_provider.complete",side_effect=AssertionError), patch(
                "jackyun_report.read_page",side_effect=AssertionError):
            reply = ask("库存 00000000")
            for expected in ["12.5组","-3组","测试仓","超过4小时","负数"]:
                self.assertIn(expected,reply)
            self.assertIn("未找到",ask("库存 00000"))
            self.assertIn("-3组",ask("库存 GO-00000"))
            self.assertIn("仅支持查询",ask("修改库存 00000000"))
            self.assertEqual(jackyun_report.load_report(catalog)["rows"][0]["useQuantity"],-3)

    def test_rebate_contracts_permissions_and_agent_file_gate(self):
        self.assertEqual(Browser().call("/api/rebate-contracts")[0], 401)
        self.assertEqual(Browser().call("/api/rebate-contracts", {})[0], 401)

        for user in ("group-editor", "other-viewer"):
            b = self.login(user)
            self.assertEqual(b.call("/api/rebate-contracts")[0], 403)
            self.assertEqual(b.call("/api/rebate-contracts", {})[0], 403)

        missing = Path(self.root.name) / "missing-agent.json"
        for user in ("test-owner", "finance-user"):
            b = self.login(user)
            self.assertEqual(b.call("/api/rebate-contracts?client=QA&product=%E5%B7%A8%E9%87%8F%E5%8D%83%E5%B7%9D")[0], 200)
            self.assertEqual(b.call("/api/rebate-contracts", {}, csrf=False)[0], 403)
            self.assertNotEqual(b.call("/api/rebate-contracts", {})[0], 403)

            with patch.dict(os.environ, {"ERP_AGENT_FILE": str(missing)}):
                self.assertIn(b.call("/api/rebate-contracts", {})[0], (400, 403, 404, 503))
            with patch.dict(os.environ):
                os.environ.pop("ERP_AGENT_FILE", None)
                self.assertIn(b.call("/api/rebate-contracts", {})[0], (400, 403, 404, 503))


if __name__ == "__main__":
    unittest.main()
