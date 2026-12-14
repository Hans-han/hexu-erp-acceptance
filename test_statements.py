"""Synthetic monthly ledger, versioning and customer XLSX isolation."""
import base64
from datetime import date
import io
import json
import sqlite3
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

import ad_profit
import ads
import prepayments
import qianchuan_import
import reconciliation
import statements
import trade


class MonthlyStatements(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        for module in (trade, ads, reconciliation, statements):
            module.init(db)
        now = patch.object(ads, "today", return_value=date(2026, 2, 3))
        now.start()
        self.addCleanup(now.stop)
        self.who = dict(role="finance", name="内勤测试")
        self.key = dict(client="甲", month="2026-01")
        for client, key in (("甲","101"),("乙","202")):
            ads.account(db, dict(account_id=key, client=client, start_date="2026-01-30",
                                 wallet_id="内部钱包"+key))
        self.spend("2026-01-30", 0)
        self.spend("2026-01-30", 998877, "202")

    def spend(self, day, amount, key="101"):
        ads.spend_row(self.db, dict(account_id=key, date=day, spend=amount, eligible=amount//2))

    def get(self, **kwargs):
        return statements.api(self.db, "GET", {}, {**self.key, **kwargs}, self.who)

    def archive(self, preview=None, **kwargs):
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
        preview = preview or self.get()
        args = dict(**self.key, expected_revision=preview["latest_revision"], digest=preview["digest"])
        return statements.api(self.db, "POST", {**args, **kwargs}, {}, self.who)

    def policy(self, key, layer, **kwargs):
        p = dict(policy_id=key, client="甲", name="内部政策"+key, mode="flat", layer=layer,
                 start_date="2026-01-01", end_date="2026-12-31", tiers=[dict(min=0, bps=100)])
        ads.add_policy(self.db, {**p, **kwargs})

    def test_spend_excludes_other_clients_and_distinguishes_zero_from_missing(self):
        opts = statements.api(self.db, "GET", {}, {}, self.who)
        self.assertEqual(sorted(opts["clients"]), sorted(["甲","乙"]))
        self.assertEqual(opts["month"], "2026-01")
        s = self.get()["statement"]
        d = s["spend"]
        self.assertEqual((d["posted"],d["expected"],d["known"],d["amount"]), (1,2,0,None))
        self.assertEqual([r["amount"] for r in d["rows"]], [0, None])
        self.spend("2026-01-31", 0)
        qianchuan_import.apply_daily(self.db, [
            dict(advertiser_id="101", day="2026-01-30", cost_cents=1),
            dict(advertiser_id="202", day="2026-01-30", cost_cents=1)])
        d = self.get()["statement"]["spend"]
        self.assertEqual((d["missing"], d["amount"], d["pending"]), (0,0,1))
        current = self.get(month="2026-02")["statement"]
        self.assertEqual(current["end"], "2026-02-03")
        self.assertIn("账月尚未结束", current["warnings"])
        for month in ("2026-03", "2026-2", "2026-14"):
            with self.assertRaises(ValueError):
                self.get(month=month)

    def test_prepaid_loan_and_cross_month_reversals(self):
        db = self.db
        for ref, client in [("D","甲"),("OTHER","乙")]:
            prepayments.register(db, dict(client=client, ref=ref, received_on="2025-12-10", amount=10000))
            ads.add_advance(db, dict(client=client, ref="A"+ref, date="2025-12-11", due="2026-01-30",
                                     amount=8000, owner="跟进人"))
        prepayments.apply(db, dict(ref="U", deposit_ref="D", target_type="advance",
                                    target="AD", applied_on="2025-12-20", amount=2000))
        prepayments.adjust(db, dict(kind="reverse", ref="R", use_ref="U", deposit_ref="D",
                                      day="2026-01-05", reason="测试", _actor="财务"))
        prepayments.register(db, dict(client="甲", ref="NEW", received_on="2026-01-06", amount=400))
        prepayments.apply(db, dict(ref="V", deposit_ref="D", target_type="advance",
                                    target="AD", applied_on="2026-01-10", amount=1500))
        prepayments.adjust(db, dict(kind="refund", ref="F", deposit_ref="D",
                                      day="2026-01-12", amount=500, reason="退款", _actor="财务"))
        ads.repay(db, dict(ref="Q", advance_ref="AD", date="2026-01-20", amount=1000))
        ads.repay(db, dict(ref="FUTURE", advance_ref="AD", date="2026-02-01", amount=1000))
        ads.add_advance(db, dict(client="甲", ref="AD2", date="2026-01-20", due="2026-01-31", amount=200))
        s = self.get()["statement"]
        cash, loans = s["deposits"], s["advances"]
        self.assertEqual([cash[k] for k in ("opening","receipts","applied","reversed","refunded","closing")],
                         [8000,400,1500,2000,500,8400])
        self.assertEqual([loans[k] for k in ("opening","principal","repaid","closing","overdue")],
                         [6000,200,500,5700,5500])
        self.assertEqual([p["kind"] for p in loans["rows"][0]["payments"]],["预存冲正","预存抵还","直接回款"])
        self.assertEqual(self.get(month="2026-02")["statement"]["advances"]["opening"],5700)

    def test_confirmed_rebates_count_once_and_exclude_pooled_and_open_periods(self):
        self.spend("2026-01-31", 10000)
        self.spend("2026-01-31", 20000, "202")
        self.policy("customer","customer")
        self.policy("platform","agency", combination="stack", component="直返")
        self.policy("pooled","agency", pooled_clients=["甲","乙"], combination="stack", component="合并奖励")
        self.policy("quarter","agency", cycle="quarterly", combination="stack", component="季度")
        for key, amount in (("customer",100),("platform",300),("pooled",800),("quarter",900)):
            ads.confirm_rebate(self.db, dict(policy_id=key, date="2026-01-31", amount=amount, _actor="试算"))
        ads.confirm_rebate(self.db, dict(policy_id="customer", month="2026-01", amount=150,
                                         reason="补差", expected_version=1, _actor="试算"))
        r = self.get()["statement"]["rebates"]
        self.assertEqual((r["customer"]["amount"], r["agency"]["amount"]), (150,300))
        indexed = {v["policy_id"]:v for v in r["rows"]}
        self.assertEqual(indexed["customer"]["version"], 2)
        self.assertEqual(indexed["pooled"]["status"], "合并客户未分摊")
        self.assertIsNone(indexed["quarter"]["actual"])
        self.assertIsNone(self.get(client="乙")["statement"]["rebates"]["agency"]["amount"])
        self.assertIsNone(self.get(month="2026-02")["statement"]["rebates"]["customer"]["amount"])

    def test_profit_alternatives_and_revised_spend(self):
        self.spend("2026-01-30", 9000)
        self.spend("2026-01-31", 10000)
        for bps in (100,200):
            p = dict(client="甲", ref_start="2026-01-30", ref_end="2026-01-30",
                     start="2026-01-31", end="2026-01-31", quality_bps=0, first_bps=0, customer_bps=bps)
            quote = ad_profit.preview(self.db, p)
            ad_profit.save(self.db, dict(p, _actor="试算", version=quote["version"]))
            s = self.get()["statement"]
            if bps == 100:
                self.assertEqual(s["profit"], quote["profit"])
        self.assertIsNone(s["profit"])
        self.assertEqual([r["status"] for r in s["snapshots"]], ["重叠","重叠"])
        self.spend("2026-01-31", 10001)
        s = self.get()["statement"]
        self.assertEqual([r["status"] for r in s["snapshots"]], ["待重算","待重算"])
        self.assertEqual(s["included"], 0)

    def test_legacy_zero_reference_snapshot_excluded_from_summary(self):
        self.spend("2026-01-31", 10000)
        p = dict(client="甲", ref_start="2026-01-30", ref_end="2026-01-30",
                 start="2026-01-31", end="2026-01-31", quality_bps=0, first_bps=0, customer_bps=100)
        quote = ad_profit.preview(self.db, p)
        legacy = {k: v for k, v in quote.items() if k not in ("policy_pending", "scenarios")}
        legacy.update(growth=0, growth_rate_pct=0.0, total=150, profit=50, version="legacy-zero")
        self.db.execute(
            "INSERT INTO ad_profit_snapshots(client,version,actor,created_at,result) VALUES(?,?,?,?,?)",
            ("甲", "legacy-zero", "旧试算", "2026-02-01 00:00:00", json.dumps(legacy)),
        )
        s = self.get()["statement"]
        self.assertEqual([r["status"] for r in s["snapshots"]], ["政策待确认"])
        self.assertEqual(s["included"], 0)
        self.assertIsNone(s["profit"])
        row = self.db.execute("SELECT * FROM ad_profit_snapshots WHERE version='legacy-zero'").fetchone()
        assessed = ad_profit.assess(self.db, row)
        self.assertTrue(assessed["stale"])
        self.assertTrue(assessed["policy_pending"])
        self.assertEqual((assessed["total"], assessed["profit"]), (150, 50))

    def test_immutable_download_version_and_stale_preview(self):
        preview = self.get()
        self.assertEqual(self.archive(preview)["revision"], 1)
        self.assertTrue(self.archive(preview)["duplicate"])
        first = self.get(revision="1",download="customer")
        self.spend("2026-01-31", 1250)
        with self.assertRaisesRegex(ValueError,"依据版本已变化"):
            self.archive(preview)
        with self.assertRaisesRegex(ValueError,"版本已变化"):
            self.archive(expected_revision=0)
        self.assertEqual(self.archive()["revision"], 2)
        statements.init(self.db)
        self.assertEqual(self.get(revision="1")["statement"], preview["statement"])
        self.assertEqual(self.get(revision="1",download="customer"), first)
        self.assertEqual(self.get(revision=2)["statement"]["spend"]["amount"], 1250)
        self.assertEqual([v["revision"] for v in self.get()["history"]], [2, 1])
        for params in (dict(revision=0),dict(revision=1,client="乙"),dict(revision=True),
                       dict(download="internal"),dict(revision="2",download="other")):
            with self.assertRaises(ValueError):
                self.get(**params)

    def test_customer_workbook_uses_only_safe_columns_and_inline_strings(self):
        self.spend("2026-01-31", 1250)
        self.policy("客户机密","customer")
        self.policy("代理机密","agency")
        for key, amount in (("客户机密", 100), ("代理机密", 709999)):
            ads.confirm_rebate(self.db, dict(policy_id=key, month="2026-01", amount=amount))
        ads.add_advance(self.db, dict(client="甲", ref="不可披露单号", owner="内部经办",
                                      date="2026-01-31", due="2026-02-02", amount=500))
        ads.account(self.db, dict(account_id="=1+1", client="甲", start_date="2026-01-31",
                                  product="敏感产品", wallet_id="内部钱包"))
        self.archive()
        def xml(kind):
            result=self.get(revision=1, download=kind)
            with ZipFile(io.BytesIO(base64.b64decode(result["content"]))) as z:
                self.assertIsNone(z.testzip())
                data=z.read("xl/worksheets/sheet1.xml").decode()
                root=ElementTree.fromstring(data)
                self.assertFalse(root.findall(".//{*}f"))
                return data
        customer, internal = xml("customer"), xml("internal")
        self.assertIn("客户核对版",customer)
        self.assertIn("=1+1",customer)
        self.assertIn("对客返点明细", customer)
        for marker in ("内部经办","不可披露单号","客户机密","代理机密","7099.99","合格消耗","利润","敏感产品"):
            self.assertNotIn(marker, customer)
            self.assertIn(marker, internal)
        for marker in ("内部钱包","9988.77"):
            self.assertNotIn(marker, customer+internal)

    def test_authorization_and_read_only_demo(self):
        for role in ("operations","editor","customer","viewer"):
            with self.assertRaises(ValueError):
                statements.api(self.db, "GET", {}, self.key, dict(role=role))
        demo = dict(role="editor",demo=True)
        self.assertIn("statement", statements.api(self.db, "GET", {}, self.key, demo))
        with self.assertRaises(ValueError):
            statements.api(self.db, "POST", self.key, {}, demo)
        with self.assertRaises(ValueError):
            statements.api(self.db, "GET", {}, dict(**self.key,revision=1,download="customer"), demo)
        self.assertEqual(self.get()["history"], [])


class StatementRequests(unittest.TestCase):
    def test_isolated_wsgi_permissions_conflict_and_download(self):
        import os
        import secrets
        import tempfile
        import server
        from test_server import Browser

        path = "/api/agency-statements"
        query = "?client=甲&month=2025-01"
        secret = secrets.token_urlsafe(24)
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, ERP_DEMO="0",
                ERP_DB=root+"/training.db", ERP_ADMIN_USER="finance-test", ERP_ADMIN_PASSWORD=secret):
            server.initialize()
            browser = Browser()
            call = browser.call
            self.assertEqual(call(path)[0], 401)
            self.assertEqual(call("/api/login", dict(username="finance-test", password=secret))[0], 200)
            self.assertEqual(call("/api/ads/accounts", dict(account_id="101", client="甲",
                                                         wallet_id="W", start_date="2025-01-31"))[0], 200)
            request = dict(client="甲", month="2025-01", expected_revision=0, _actor="冒名",
                           digest=call(path+query)[1]["digest"])
            self.assertEqual(call(path, request, csrf=False)[0], 403)
            self.assertEqual(call("/api/ads/spend", dict(account_id="101", date="2025-01-31",
                                                        spend=25000, eligible=12000))[0], 200)
            self.assertEqual(call(path, request)[0], 409)
            request["digest"] = call(path+query)[1]["digest"]
            self.assertEqual(call(path, request)[1]["revision"], 1)
            self.assertEqual(call(path+query+"&revision=1")[1]["history"][0]["actor"], "finance-test")
            download = path+query+"&revision=1&download=customer"
            self.assertEqual(call(download)[0], 200)
            viewer = dict(username="viewer-test", password=secrets.token_urlsafe(24))
            self.assertEqual(call("/api/staff/credentials", dict(operation="create", **viewer))[0], 200)
            call("/api/logout", {})
            self.assertEqual(call("/api/login", viewer)[0], 200)
            self.assertEqual(call(download)[0], 403)
            self.assertEqual(call(path, request)[0], 403)
