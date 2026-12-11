"""Business failure tests. Run with python3 qa/test_release_faults.py -v in the release directory."""
import contextlib
import datetime as dt
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jobs
import server
from test_server import Browser


class ReleaseFaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"ERP_DB": str(Path(tmp.name) / "isolated.db"), "ERP_DEMO": "1"})
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.browser = Browser()
        self.assertEqual(self.browser.call("/api/login", {"demo": True}, host="localhost")[0], 200)
        self.today = jobs.now().date()

    def request(self, route, body=None):
        status, result = self.browser.call("/api/" + route, body)
        self.assertEqual(status, 200, result)
        return result

    def date(self, offset=0):
        return (self.today + dt.timedelta(days=offset)).isoformat()

    def group(self, code, start=0, end=0, kind="代发"):
        self.request("trade/groups", dict(code=code, name=code, brand="测试品牌", client="测试客户",
            starts_on=self.date(start), ends_on=self.date(end), items=[dict(sku="T", name="测试品",
            warehouse="测试仓", kind=kind, retail_cents=10000, supply_cents=10000, cost_cents=5000)]))

    def stock(self, units, kind="代发", offset=0):
        self.request("trade/stock", dict(ref="COUNT", warehouse="测试仓", sku="T",
            owner="本公司" if kind == "自有" else "测试品牌", quantity=units, occurred_on=self.date(offset)))

    def quota(self, group, capacity):
        self.request("trade/quotas", dict(group_code=group, sku="T", capacity=capacity))

    def order(self, group, ref, status="已发货", offset=0):
        return dict(source_id=ref, line_no="1", order_no=ref, group_code=group,
                    sku="T", qty=1, ordered_on=self.date(offset), status=status)

    def race(self, route, bodies):
        barrier = Barrier(len(bodies))
        def submit(body):
            client = Browser()
            client.sid, client.csrf = self.browser.sid, self.browser.csrf
            barrier.wait(timeout=5)
            return client.call("/api/" + route, body)[0]
        with ThreadPoolExecutor(max_workers=len(bodies)) as pool:
            return sorted(pool.map(submit, bodies))

    def scalar(self, query, args=()):
        with contextlib.closing(server.connect()) as db:
            return db.execute(query, args).fetchone()[0]

    def one_bank_receipt(self, advance_first):
        self.group("G")
        order_id = self.request("trade/orders", self.order("G", "SALE"))["id"]
        self.request("ads/accounts", dict(account_id="QA-AD", client="测试客户", wallet_id="QA-W", start_date=self.date()))
        self.request("ads/advances", dict(ref="ADV", client="测试客户", date=self.date(),
                                         due=self.date(), amount=10000))
        steps = [("trade/payments", dict(ref="BANK1", side="ar", paid_on=self.date(), order_id=order_id, amount=10000)),
                 ("ads/repayments", dict(ref="BANK1", advance_ref="ADV", date=self.date(), amount=10000))]
        if advance_first:
            steps.reverse()
        self.request(*steps[0])
        route, body = steps[1]
        status, _ = self.browser.call("/api/" + route, body)
        total = self.scalar("""SELECT (SELECT COALESCE(SUM(amount),0) FROM tr_vouchers WHERE ref='BANK1')
            + (SELECT COALESCE(SUM(amount),0) FROM ad_repayments WHERE ref='BANK1')""")
        self.assertEqual(total, 10000, f"同一笔100元到账累计核销了 {total/100:.2f} 元，第二次请求 HTTP {status}")
        self.assertIn(status, (400, 409))

    def test_F01_bank_receipt_order_then_advance(self):
        self.one_bank_receipt(False)

    def test_F02_bank_receipt_advance_then_order(self):
        self.one_bank_receipt(True)

    def test_F03_reschedule_preserves_shared_stock_limit(self):
        self.group("A", 0, 1)
        self.group("B", 2, 3)
        self.stock(100)
        self.quota("A", 100)
        self.quota("B", 100)
        status, _ = self.browser.call("/api/trade/window", dict(group_code="B", starts_on=self.date(), ends_on=self.date(1)))
        remaining = self.scalar("""SELECT sum(l.capacity) FROM tr_limits l JOIN tr_groups g ON g.code=l.group_code
            WHERE l.sku='T' AND g.starts_on<=? AND g.ends_on>=?""", (self.date(), self.date()))
        self.assertIn(status, (200, 400, 409))
        self.assertLessEqual(remaining, 100, f"改期后，同日承诺额度 {remaining} 件，仓可供 100 件")
        self.quota("A", 50)
        self.quota("B", 50)
        self.request("trade/window", dict(group_code="B", starts_on=self.date(), ends_on=self.date(1)))

    def test_F04_no_physical_return_before_dispatch(self):
        self.group("A", -4, 0, kind="自有")
        self.stock(10, kind="自有", offset=-4)
        oid = self.request("trade/orders", self.order("A", "LATE", "待发货", -3))["id"]
        self.request("trade/status", dict(order_id=oid, status="已发货", occurred_on=self.date()))
        status, _ = self.browser.call("/api/trade/refunds", dict(order_id=oid, source_id="EARLY",
            occurred_on=self.date(-1), qty=1, restock=1))
        returned = self.scalar("SELECT count(*) FROM tr_stock_moves WHERE ref='return:EARLY'")
        self.assertEqual(returned, 0, f"出库前的日期已写入退货库存流水，HTTP {status}")
        self.assertIn(status, (400, 409))
        accepted = dict(order_id=oid, source_id="ONTIME", occurred_on=self.date(), qty=1, restock=1)
        self.request("trade/refunds", accepted)
        self.assertTrue(self.request("trade/refunds", accepted)["duplicate"])
        self.assertEqual(self.scalar("SELECT on_hand FROM tr_stock WHERE sku='T'"), 10)

    def test_C01_last_item_two_buyers(self):
        self.group("A", kind="自有")
        self.stock(1, kind="自有")
        statuses = self.race("trade/orders", [self.order("A", ref, "待发货") for ref in ("O1", "O2")])
        self.assertEqual(statuses, [200, 400])
        self.assertEqual(self.scalar("SELECT sum(qty) FROM tr_orders WHERE group_code='A'"), 1)

    def test_C02_two_uses_of_last_deposit(self):
        self.group("A")
        oid = self.request("trade/orders", self.order("A", "SALE"))["id"]
        self.request("ads/deposits", dict(ref="BANK2", received_on=self.date(), client="测试客户", amount=10000))
        attempts = [dict(ref=ref, deposit_ref="BANK2", target_type="order", target=str(oid),
                         applied_on=self.date(), amount=10000) for ref in ("X", "Y")]
        self.assertEqual(self.race("ads/deposit-applications", attempts), [200, 400])
        self.assertEqual(self.scalar("SELECT received_cents FROM tr_lines WHERE id=?", (oid,)), 10000)
        self.assertEqual(self.request("ads/deposits")["rows"][0]["remaining"], 0)

    def test_C03_interrupted_group_report_resumes_once(self):
        self.group("A", -3, 0)
        self.request("jobs/group-schedules", dict(group_code="A", first_day=self.date(-2),
            period_days=1, cadence="once", at_time="00:00", enabled=True))
        def interrupt_after_export(*args, **kwargs):
            raise RuntimeError("测试中断：报表与下期日期尚未提交")
        timer = jobs.now()
        with contextlib.closing(server.connect()) as db:
            with self.assertRaises(RuntimeError), db, patch.object(jobs, "revise_dirty", interrupt_after_export):
                db.execute("BEGIN IMMEDIATE")
                jobs.execute_due(db, timer)
        self.assertEqual(self.scalar("SELECT count(*) FROM job_reports WHERE key LIKE 'group:%'"), 0)
        for _ in range(2):
            with contextlib.closing(server.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                jobs.execute_due(db, timer)
        self.assertEqual(self.scalar("SELECT count(*) FROM job_reports WHERE key LIKE 'group:%' AND state='完成'"), 1)
        self.assertEqual(self.scalar("SELECT enabled FROM job_group_schedules WHERE group_code='A'"), 0)

    def test_C04_partial_batch_can_be_repaired_and_replayed(self):
        self.group("A")
        rows = [self.order("A", "B1"), self.order("missing", "B2")]
        token = "isolated-test-token-" + "a" * 24
        def submit():
            return self.browser.call("/api/v1/import", {"kind": "orders", "rows": rows}, bearer=token)
        with patch.dict(os.environ, {"ERP_IMPORT_TOKEN": token, "ERP_IMPORT_KINDS": "orders"}):
            self.assertEqual(submit()[0], 400)
            self.assertEqual(self.scalar("SELECT count(*) FROM tr_orders WHERE group_code='A'"), 0)
            rows[1]["group_code"] = "A"
            self.assertEqual(submit()[0], 200)
            self.assertTrue(submit()[1]["duplicate"])
        self.assertEqual(self.scalar("SELECT count(*) FROM tr_orders WHERE group_code='A'"), 2)

if __name__ == "__main__":
    unittest.main()
