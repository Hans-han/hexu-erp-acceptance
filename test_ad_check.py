"""ad_check.py 与 /api/ad-check、/api/ad-readiness 集成测试。"""

import contextlib
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import ad_check
import ads
import portal
import qianchuan_import
import server
import staff_scope
from test_server import Browser, set_demo_fixture_password


class AdCheckProductionSuite(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.admin_pw = secrets.token_urlsafe(24)
        env = patch.dict(
            os.environ,
            {
                "ERP_DEMO": "0",
                "ERP_DB": str(Path(self.root.name) / "prod.sqlite3"),
                "ERP_ADMIN_USER": "admin",
                "ERP_ADMIN_PASSWORD": self.admin_pw,
            },
        )
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.b = Browser()
        self.assertEqual(
            self.b.call("/api/login", {"username": "admin", "password": self.admin_pw})[0],
            200,
        )
        with contextlib.closing(server.connect()) as db, db:
            ads.account(
                db,
                {
                    "account_id": "00123456789012345678",
                    "client": "客户甲",
                    "wallet_id": "W1",
                    "start_date": "2026-01-01",
                    "product": "巨量千川",
                },
            )
            ads.account(
                db,
                {
                    "account_id": "2002",
                    "client": "客户甲",
                    "wallet_id": "W1",
                    "start_date": "2026-01-02",
                    "product": "巨量千川",
                },
            )
            ads.account(
                db,
                {
                    "account_id": "3003",
                    "client": "客户甲",
                    "wallet_id": "W1",
                    "start_date": "2026-01-01",
                    "product": "巨量方舟",
                },
            )
            ads.account(
                db,
                {
                    "account_id": "4004",
                    "client": "客户乙",
                    "wallet_id": "W2",
                    "start_date": "2026-01-01",
                    "product": "巨量千川",
                },
            )
            # ad_spend.spend 与 eligible 故意不同，验证核对使用 spend
            ads.spend_row(
                db,
                {
                    "account_id": "00123456789012345678",
                    "date": "2026-01-01",
                    "spend": 10000,
                    "eligible": 5000,
                },
            )
            ads.spend_row(
                db,
                {
                    "account_id": "00123456789012345678",
                    "date": "2026-01-02",
                    "spend": 20000,
                    "eligible": 15000,
                },
            )
            ads.spend_row(
                db,
                {
                    "account_id": "2002",
                    "date": "2026-01-02",
                    "spend": 0,
                    "eligible": 0,
                },
            )
            ads.spend_row(
                db,
                {
                    "account_id": "4004",
                    "date": "2026-01-01",
                    "spend": 99999,
                    "eligible": 99999,
                },
            )

    def test_meta_and_reconcile_rules_and_ledger_immutability(self):
        status, meta = self.b.call("/api/ad-check")
        self.assertEqual(status, 200)
        self.assertEqual(meta["clients"], ["客户乙", "客户甲"])
        self.assertEqual(meta["default_date"], "2026-01-02")
        self.assertFalse(meta["demo"])

        # sample=1 仅 demo 可用
        self.assertEqual(self.b.call("/api/ad-check?sample=1")[0], 403)

        # 含 BOM、前导 0 长 ID、零值、同键同额去重、差额、缺平台、缺 ERP、双方缺报
        csv_text = (
            "\ufeff日期,账户ID,消耗(元)\n"
            "2026-01-01,00123456789012345678,100.00\n"
            "2026-01-01,00123456789012345678,100\n"
            "2026-01-02,2002,0.00\n"
            "2026-01-03,00123456789012345678,15.5\n"
        )
        with contextlib.closing(server.connect()) as db:
            audit_before = db.execute("SELECT COUNT(*) FROM erp_audit").fetchone()[0]
            spend_before = [dict(r) for r in db.execute("SELECT * FROM ad_spend ORDER BY account_id, date")]

        status, res = self.b.call(
            "/api/ad-check",
            {
                "client": "客户甲",
                "start": "2026-01-01",
                "end": "2026-01-03",
                "csv": csv_text,
            },
        )
        self.assertEqual(status, 200, res)
        self.assertEqual(res["duplicate_lines"], [3])
        self.assertTrue(res["warnings"])

        by_key = {(r["date"], r["account_id"]): r for r in res["rows"]}
        # 2002 启用日为 2026-01-02，不应包含 2026-01-01
        self.assertNotIn(("2026-01-01", "2002"), by_key)
        self.assertEqual(by_key[("2026-01-01", "00123456789012345678")]["status"], "matched")
        self.assertEqual(by_key[("2026-01-02", "00123456789012345678")]["status"], "missing_platform")
        self.assertEqual(by_key[("2026-01-02", "2002")]["status"], "matched")
        self.assertEqual(by_key[("2026-01-02", "2002")]["platform_cents"], 0)
        self.assertEqual(by_key[("2026-01-03", "00123456789012345678")]["status"], "missing_erp")
        self.assertEqual(by_key[("2026-01-03", "00123456789012345678")]["platform_cents"], 1550)
        self.assertEqual(by_key[("2026-01-03", "2002")]["status"], "missing_both")

        # 账本与 erp_audit 不变（仅 preview 逻辑）
        with contextlib.closing(server.connect()) as db:
            audit_after = db.execute("SELECT COUNT(*) FROM erp_audit").fetchone()[0]
            spend_after = [dict(r) for r in db.execute("SELECT * FROM ad_spend ORDER BY account_id, date")]
        self.assertEqual(audit_before, audit_after)
        self.assertEqual(spend_before, spend_after)

    def test_offsetting_differences_and_pending_review_isolation(self):
        with contextlib.closing(server.connect()) as db, db:
            # 给 2002 在 01-02 记 10000 分，制造正负相抵：+5000 和 -5000
            db.execute(
                "UPDATE ad_spend SET spend=10000, eligible=8000 WHERE account_id='2002' AND date='2026-01-02'"
            )
            # 在 01-02 对客户甲 2002 与客户乙 4004 插入待复核观察值
            qianchuan_import.apply_daily(
                db,
                [
                    {"advertiser_id": "2002", "day": "2026-01-02", "cost_cents": 15000},
                    {"advertiser_id": "4004", "day": "2026-01-01", "cost_cents": 88888},
                ],
            )

        csv_text = (
            "日期,账户ID,消耗(元)\n"
            "2026-01-02,00123456789012345678,250.00\n"
            "2026-01-02,2002,50.00\n"
        )
        status, res = self.b.call(
            "/api/ad-check",
            {"client": "客户甲", "start": "2026-01-02", "end": "2026-01-02", "csv": csv_text},
        )
        self.assertEqual(status, 200, res)
        s = res["summary"]
        self.assertEqual(s["net_diff_cents"], 0)
        self.assertEqual(s["abs_diff_cents"], 10000)
        self.assertFalse(s["all_matched"])
        self.assertEqual(s["pending_review_count"], 1)

        # 即使平台与 ERP 金额完全一致，pending_review 仍保持 True 且 all_matched 为 False
        matched_csv = (
            "日期,账户ID,消耗(元)\n"
            "2026-01-02,00123456789012345678,200.00\n"
            "2026-01-02,2002,100.00\n"
        )
        status2, res2 = self.b.call(
            "/api/ad-check",
            {"client": "客户甲", "start": "2026-01-02", "end": "2026-01-02", "csv": matched_csv},
        )
        self.assertEqual(status2, 200)
        self.assertEqual(res2["summary"]["diff_count"], 0)
        self.assertEqual(res2["summary"]["pending_review_count"], 1)
        self.assertFalse(res2["summary"]["all_matched"])

    def test_csv_and_input_validation_errors(self):
        # JSON 仅允许 client, start, end, csv 四个字符串
        self.assertEqual(
            self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": "a", "extra": "x"},
            )[0],
            400,
        )
        self.assertEqual(
            self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": 123},
            )[0],
            400,
        )

        # 日期范围：超过 31 天 / 未来日期 / 倒挂
        base_csv = "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,10.00"
        self.assertEqual(
            self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-02-01", "csv": base_csv},
            )[0],
            400,
        )
        self.assertEqual(
            self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2099-01-01", "end": "2099-01-01", "csv": base_csv},
            )[0],
            400,
        )
        self.assertEqual(
            self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-03", "end": "2026-01-01", "csv": base_csv},
            )[0],
            400,
        )

        bad_csvs = [
            "",
            "日期,账户ID,消耗(元)\n",
            "日期,账户,消耗(元)\n2026-01-01,00123456789012345678,10.00",
            "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,1e2",
            "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,-1.00",
            "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,1,000.00",
            "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,10.123",
            "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,",
            "日期,账户ID,消耗(元)\n2026-01-02,00123456789012345678,10.00",  # 日期越界
            "日期,账户ID,消耗(元)\n2026-01-01,2002,10.00",  # 未启用
            "日期,账户ID,消耗(元)\n2026-01-01,3003,10.00",  # 非千川
            "日期,账户ID,消耗(元)\n2026-01-01,4004,10.00",  # 非本客户
            "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,10.00\n2026-01-01,00123456789012345678,20.00",  # 重复冲突
        ]
        for bad in bad_csvs:
            st, body = self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": bad},
            )
            self.assertEqual(st, 400, (bad, body))
            self.assertNotIn("4004", body["error"])
            self.assertNotIn("客户乙", body["error"])
            self.assertNotIn("3003", body["error"])

        # 超过 2 MiB 与超过 10000 行
        too_big = "日期,账户ID,消耗(元)\n" + ("2026-01-01,00123456789012345678,1.00\n" * 60000)
        self.assertEqual(
            self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": too_big},
            )[0],
            400,
        )
        too_many_rows = "日期,账户ID,消耗(元)\n" + ("2026-01-01,00123456789012345678,1.00\n" * 10001)
        self.assertEqual(
            self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": too_many_rows},
            )[0],
            400,
        )

    def test_permissions_and_csrf_and_readiness(self):
        # 匿名 401
        self.assertEqual(Browser().call("/api/ad-check")[0], 401)
        self.assertEqual(Browser().call("/api/ad-readiness")[0], 401)
        self.assertEqual(
            Browser().call("/api/ad-check", {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": "x"})[0],
            401,
        )
        # 缺少 CSRF 403
        self.assertEqual(
            self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,1.00"},
                csrf=False,
            )[0],
            403,
        )

        # 建立不同角色用户验证权限隔离
        pw = secrets.token_urlsafe(24)
        with contextlib.closing(server.connect()) as db, db:
            for uname, role, job in [
                ("fin1", "editor", "finance"),
                ("ops1", "editor", "operations"),
                ("ed1", "editor", None),
                ("vw1", "viewer", None),
                ("scoped_fin", "editor", "finance"),
            ]:
                uid = db.execute(
                    "INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,?)",
                    (uname, server.hash_password(pw), role),
                ).lastrowid
                if job:
                    db.execute("INSERT INTO erp_job_roles VALUES(?,?)", (uid, job))
            db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES('cust1',?,'viewer')", (server.hash_password(pw),))
            cid = db.execute("SELECT id FROM portal_clients WHERE client='客户甲'").fetchone()[0]
            portal.bind(db, "cust1", cid, 1)
            staff_scope.save(
                db,
                {
                    "username": "scoped_fin",
                    "restricted": True,
                    "expected_version": 0,
                    "grants": [{"client": "客户甲", "accounts": []}],
                    "reason": "测试受限",
                },
                {"id": 1, "name": "admin"},
            )

        def login_as(uname):
            br = Browser()
            self.assertEqual(br.call("/api/login", {"username": uname, "password": pw})[0], 200)
            return br

        # finance 允许
        fin = login_as("fin1")
        self.assertEqual(fin.call("/api/ad-check")[0], 200)
        self.assertEqual(fin.call("/api/ad-readiness")[0], 200)
        self.assertEqual(
            fin.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": "日期,账户ID,消耗(元)\n2026-01-01,00123456789012345678,100.00"},
            )[0],
            200,
        )

        # operations, editor(泛权限), viewer, ad_scoped, customer 全部 403
        for uname in ("ops1", "ed1", "vw1", "scoped_fin", "cust1"):
            br = login_as(uname)
            self.assertEqual(br.call("/api/ad-check")[0], 403, uname)
            self.assertEqual(br.call("/api/ad-readiness")[0], 403, uname)
            self.assertEqual(
                br.call(
                    "/api/ad-check",
                    {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": "x"},
                )[0],
                403,
                uname,
            )

        # /api/ad-readiness 参数校验与 40104 / ready 校验
        st, r1 = self.b.call(
            "/api/ad-readiness?enterprise_verified=1&app_approved=1&read_scope=1&account_authorized=1&business_code=40104"
        )
        self.assertEqual(st, 200)
        self.assertEqual((r1["status"], r1["step"]), ("blocked", "token_valid"))
        self.assertIn("40104", r1["message"])
        self.assertTrue(r1["self_reported"])

        st, r2 = self.b.call(
            "/api/ad-readiness?enterprise_verified=1&app_approved=1&read_scope=1&account_authorized=1&token_valid=1&report_reconciled=1"
        )
        self.assertEqual(st, 200)
        self.assertEqual(r2["status"], "ready")
        self.assertEqual(r2["message"], "所填接入条件均已核对通过。")

        for bad_q in (
            "enterprise_verified=2",
            "business_code=abc",
            "business_code=1234567890",
            "unknown_param=1",
        ):
            self.assertEqual(self.b.call("/api/ad-readiness?" + bad_q)[0], 400, bad_q)


class AdCheckDemoSuite(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        env = patch.dict(
            os.environ,
            {"ERP_DEMO": "1", "ERP_DB": str(Path(self.root.name) / "demo.sqlite3")},
        )
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.b = Browser()
        pw = set_demo_fixture_password()
        self.assertEqual(self.b.call("/api/login", {"username": "demo", "password": pw})[0], 200)

    def test_demo_sample_get_works_and_post_is_forbidden(self):
        st, res = self.b.call("/api/ad-check?sample=1")
        self.assertEqual(st, 200, res)
        self.assertTrue(res["demo"])
        self.assertTrue(res["sample"])
        self.assertGreater(res["summary"]["abs_diff_cents"], 0)
        self.assertFalse(res["summary"]["all_matched"])

        # demo 禁止 POST /api/ad-check
        st_post, _ = self.b.call(
            "/api/ad-check",
            {"client": res["client"], "start": res["start"], "end": res["end"], "csv": res["sample_csv"]},
        )
        self.assertEqual(st_post, 403)

        # demo 下允许 GET /api/ad-readiness
        st_ready, ready = self.b.call("/api/ad-readiness?enterprise_verified=1")
        self.assertEqual(st_ready, 200)
        self.assertEqual((ready["status"], ready["step"]), ("unknown", "app_approved"))


class AdCheckReviewFixesSuite(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.admin_pw = secrets.token_urlsafe(24)
        env = patch.dict(
            os.environ,
            {
                "ERP_DEMO": "0",
                "ERP_DB": str(Path(self.root.name) / "review.sqlite3"),
                "ERP_ADMIN_USER": "admin",
                "ERP_ADMIN_PASSWORD": self.admin_pw,
            },
        )
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.b = Browser()
        self.assertEqual(
            self.b.call("/api/login", {"username": "admin", "password": self.admin_pw})[0],
            200,
        )
        with contextlib.closing(server.connect()) as db, db:
            ads.account(
                db,
                {
                    "account_id": "2002",
                    "client": "客户甲",
                    "wallet_id": "W1",
                    "start_date": "2026-01-01",
                    "product": "巨量千川",
                },
            )
            ads.account(
                db,
                {
                    "account_id": "2003",
                    "client": "客户甲",
                    "wallet_id": "W1",
                    "start_date": "2026-01-01",
                    "product": "巨量千川",
                },
            )
            ads.spend_row(
                db,
                {"account_id": "2002", "date": "2026-01-01", "spend": 10000, "eligible": 8000},
            )
            # 未来日期不应成为 meta.default_date
            ads.spend_row(
                db,
                {"account_id": "2002", "date": "2099-12-31", "spend": 100, "eligible": 100},
            )

    def test_csv_strict_ascii_length_and_id_spaces(self):
        long_field = "a" * 131080
        bad_cases = [
            '日期,账户ID,消耗(元)\n2026-01-01,2002,"1.51',
            "日期,账户ID,消耗(元)\n2026-01-01,2002,０.０１",
            "日期,账户ID,消耗(元)\n2026-01-01,2002," + ("0" * 5000) + ".00",
            f"日期,账户ID,消耗(元)\n2026-01-01,{long_field},1.00",
            "日期,账户ID,消耗(元)\n2026-01-01, 2002 ,100.00",
        ]
        for bad in bad_cases:
            st, body = self.b.call(
                "/api/ad-check",
                {"client": "客户甲", "start": "2026-01-01", "end": "2026-01-01", "csv": bad},
            )
            self.assertEqual(st, 400, body)

        st_meta, meta = self.b.call("/api/ad-check")
        self.assertEqual(st_meta, 200)
        self.assertEqual(meta["default_date"], "2026-01-01")
        self.assertLessEqual(meta["default_date"], meta["today"])

    def test_strict_query_params_and_actor_field_rejection(self):
        for path in (
            "/api/ad-readiness?token=secretval",
            "/api/ad-readiness?token=",
            "/api/ad-readiness?enterprise_verified=1&enterprise_verified=0",
            "/api/ad-check?xyz=secretval",
            "/api/ad-check?sample=0&sample=1",
        ):
            st, body = self.b.call(path)
            self.assertEqual(st, 400, (path, body))
            self.assertNotIn("secretval", body["error"])
            self.assertNotIn("xyz", body["error"])

        st, body = self.b.call(
            "/api/ad-check",
            {
                "client": "客户甲",
                "start": "2026-01-01",
                "end": "2026-01-01",
                "csv": "日期,账户ID,消耗(元)\n2026-01-01,2002,100.00",
                "_actor": "spoof",
            },
        )
        self.assertEqual(st, 400, body)

    def test_null_totals_when_incomparable_or_side_missing_and_anomaly_count(self):
        st, res = self.b.call(
            "/api/ad-check",
            {
                "client": "客户甲",
                "start": "2026-01-02",
                "end": "2026-01-02",
                "csv": "日期,账户ID,消耗(元)\n2026-01-02,2002,12.34",
            },
        )
        self.assertEqual(st, 200, res)
        s = res["summary"]
        self.assertEqual(s["comparable_count"], 0)
        self.assertIsNone(s["net_diff_cents"])
        self.assertIsNone(s["abs_diff_cents"])
        self.assertIsNone(s["comparable_platform_cents"])
        self.assertIsNone(s["comparable_erp_cents"])
        self.assertEqual(s["platform_total_cents"], 1234)
        self.assertIsNone(s["erp_total_cents"])
        self.assertEqual(s["anomaly_count"], 2)

        with contextlib.closing(server.connect()) as db, db:
            qianchuan_import.apply_daily(
                db,
                [{"advertiser_id": "2002", "day": "2026-01-01", "cost_cents": 12000}],
            )
        st2, res2 = self.b.call(
            "/api/ad-check",
            {
                "client": "客户甲",
                "start": "2026-01-01",
                "end": "2026-01-01",
                "csv": "日期,账户ID,消耗(元)\n2026-01-01,2002,100.00",
            },
        )
        self.assertEqual(st2, 200, res2)
        s2 = res2["summary"]
        self.assertEqual(s2["matched_count"], 1)
        self.assertEqual(s2["pending_review_count"], 1)
        self.assertEqual(s2["anomaly_count"], 2)
        expected_anomalies = [r for r in res2["rows"] if r["status"] != "matched" or r["pending_review"]]
        self.assertEqual(s2["anomaly_count"], len(expected_anomalies))

    def test_large_account_count_join_and_demo_sample_comma_account(self):
        with contextlib.closing(server.connect()) as db, db:
            db.execute("INSERT INTO ad_clients(client) VALUES('大客户')")
            for idx in range(1100):
                acc_id = f"9{idx:06d}"
                db.execute(
                    "INSERT INTO ad_accounts(account_id,client,product,start_date,wallet_id) VALUES(?,?,?,?,?)",
                    (acc_id, "大客户", "巨量千川", "2026-01-01", "W-BIG"),
                )
            db.execute("INSERT INTO ad_spend VALUES('9000000','2026-01-01',5000,4000)")

        st, res = self.b.call(
            "/api/ad-check",
            {
                "client": "大客户",
                "start": "2026-01-01",
                "end": "2026-01-01",
                "csv": "日期,账户ID,消耗(元)\n2026-01-01,9000000,50.00",
            },
        )
        self.assertEqual(st, 200, res)
        self.assertEqual(res["summary"]["total_rows"], 1100)
        self.assertEqual(res["summary"]["matched_count"], 1)

        with contextlib.closing(server.connect()) as db, db:
            db.execute("INSERT INTO ad_clients(client) VALUES('逗号客户')")
            db.execute(
                "INSERT INTO ad_accounts(account_id,client,product,start_date,wallet_id) VALUES('ACC,001','逗号客户','巨量千川','2026-01-01','W-C')"
            )
            db.execute("INSERT INTO ad_spend VALUES('ACC,001','2026-01-01',10000,8000)")
            sample_res = ad_check.sample(
                db, {"client": "逗号客户", "start": "2026-01-01", "end": "2026-01-01"}
            )
            self.assertIn('"ACC,001"', sample_res["sample_csv"])
            self.assertEqual(sample_res["rows"][0]["account_id"], "ACC,001")


if __name__ == "__main__":
    unittest.main()
