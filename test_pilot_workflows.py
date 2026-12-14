import base64
import contextlib
import datetime as dt
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import jobs
import server
from test_server import Browser, set_demo_fixture_password


class PilotWorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{"ERP_DB":str(Path(tmp.name)/"erp.db"),"ERP_DEMO":"1"})
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.b=Browser()
        self.demo_password=set_demo_fixture_password()
        self.assertEqual(self.b.call("/api/login",{"username":"demo","password":self.demo_password})[0],200)
        self.day=jobs.now().date().isoformat()

    def post(self,path,data):
        status,body=self.b.call("/api/"+path,data)
        self.assertEqual(status,200,body)
        return body

    def get(self,path):
        status,body=self.b.call("/api/"+path)
        self.assertEqual(status,200,body)
        return body

    def create_order(self,source,qty=1,group="GR-001"):
        return self.post("trade/orders",dict(source_id=source,order_no=source,line_no="1",group_code=group,
            sku="TEA-001",ordered_on=self.day,qty=qty,supply_cents=10000,cost_cents=5000,retail_cents=15000,
            status="已发货"))["id"]

    def test_scoped_machine_feed_and_rollback(self):
        data={"kind":"spend","rows":[{"account_id":"API123","date":self.day,"spend":500,"eligible":500}]}
        token="test-only-"+"x"*35
        with patch.dict(os.environ,{"ERP_IMPORT_TOKEN":token,"ERP_IMPORT_KINDS":"spend,accounts"}):
            self.assertEqual(self.b.call("/api/v1/import",data,bearer="wrong")[0],401)
            self.assertEqual(self.b.call("/api/v1/import",dict(data,kind="payments"),bearer=token)[0],403)
            accounts={"kind":"accounts","rows":[dict(account_id="API123",client="接口客户",wallet_id="WAPI",start_date=self.day)]}
            self.assertEqual(self.b.call("/api/v1/import",accounts,bearer=token)[0],200)
            self.assertEqual(self.b.call("/api/v1/import",dict(data,rows=data["rows"]+[dict(data["rows"][0],account_id="unknown")]),bearer=token)[0],400)
            with contextlib.closing(server.connect()) as db:
                self.assertFalse(db.execute("SELECT 1 FROM ad_spend WHERE account_id='API123'").fetchone())
            self.assertEqual(self.b.call("/api/v1/import",data,bearer=token)[0],200)
            self.assertTrue(self.b.call("/api/v1/import",data,bearer=token)[1]["duplicate"])
        self.assertEqual(len(self.get("openapi.json")["paths"]["/api/v1/import"]["post"]["requestBody"]["content"]["application/json"]["schema"]["oneOf"]),8)

    def test_all_eight_machine_import_contracts(self):
        token="isolated-test-token-"+"y"*32
        rows={
            "orders":{"source_id":"API-ORD","order_no":"API-ORD","line_no":"1","group_code":"GR-001","sku":"TEA-001",
                      "ordered_on":self.day,"qty":2,"supply_cents":7000,"cost_cents":5000,"status":"已发货"},
            "retail":{"order_source_id":"API-ORD","retail_total_cents":19800},
            "refunds":{"source_id":"API-RET","order_source_id":"API-ORD","occurred_on":self.day,"qty":1},
            "payments":{"ref":"API-PAY","side":"ar","party":"青禾优选","paid_on":self.day,"order_source_id":"API-ORD","amount":3000},
            "stock":{"ref":"API-STOCK","sku":"TEA-001","warehouse":"品牌代发仓","owner":"岚山茶事","quantity":50,
                     "observed_at":jobs.now().isoformat()},
            "accounts":{"account_id":"M123","client":"接口测试","wallet_id":"M-WALLET","start_date":self.day},
            "spend":{"account_id":"M123","date":self.day,"spend":10000,"eligible":9000},
            "wallets":{"wallet_id":"M-WALLET","date":self.day,"balance":90000,"observed_at":self.day+"T20:00:00+08:00"}}
        with patch.dict(os.environ,{"ERP_IMPORT_TOKEN":token,"ERP_IMPORT_KINDS":",".join(rows)}):
            for kind,row in rows.items():
                data=dict(kind=kind,rows=[row])
                with self.subTest(kind=kind):
                    status,receipt=self.b.call("/api/v1/import",data,bearer=token)
                    self.assertEqual(status,200,receipt)
                    self.assertTrue(self.b.call("/api/v1/import",data,bearer=token)[1]["duplicate"])
        order=self.get("trade/orders?order_no=API-ORD")["rows"][0]
        self.assertEqual((order["net_sales_cents"],order["ar_cents"],order["received_cents"]),(9900,7000,3000))

    def test_finance_partial_deposit_two_orders_and_replay(self):
        ids=[self.create_order("DEP-1"),self.create_order("DEP-2",2)]
        deposit=dict(ref="BANK-123",client="青禾优选",received_on=self.day,amount=30000)
        self.post("ads/deposits",deposit)
        for index,(oid,amount) in enumerate(zip(ids,[10000,15000])):
            data=dict(ref="ALLOC-"+str(index),deposit_ref="BANK-123",applied_on=self.day,
                      target_type="order",target=str(oid),amount=amount)
            self.post("ads/deposit-applications",data)
            self.assertTrue(self.post("ads/deposit-applications",data)["duplicate"])
        self.assertEqual(self.get("ads/deposits")["rows"][0]["remaining"],5000)
        self.assertEqual(self.b.call("/api/ads/deposit-applications",dict(data,ref="too-high",amount=6000))[0],400)
        self.assertEqual(self.b.call("/api/trade/payments",dict(ref="BANK-123",order_id=ids[1],paid_on=self.day,amount=100,side="ar"))[0],400)

    def test_advance_account_and_prepayment_settlement(self):
        acct=dict(client="广告甲",account_id="ADV123",wallet_id="WTEST",start_date=self.day)
        self.post("ads/accounts",acct)
        base=dict(ref="A123",client="广告甲",date=self.day,due=self.day,amount=2000)
        self.assertEqual(self.b.call("/api/ads/advances",dict(base,account_id="other"))[0],400)
        self.post("ads/advances",dict(base,account_id="ADV123"))
        self.post("ads/deposits",dict(ref="BANK-A",client="广告甲",received_on=self.day,account_id="ADV123",amount=10000))
        data=dict(ref="USE-1",deposit_ref="BANK-A",applied_on=self.day,target_type="advance",target="A123",amount=2000)
        self.post("ads/deposit-applications",data)
        self.post("ads/deposit-applications",dict(data,ref="USE-2",target_type="ad_funding",target="ADV123",amount=5000))
        self.assertEqual(next(r for r in self.get("ads/advances")["rows"] if r["ref"]=="A123")["remaining"],0)
        self.assertEqual(self.get("ads/deposits")["rows"][0]["remaining"],3000)
        with contextlib.closing(server.connect()) as db:
            self.assertFalse(db.execute("SELECT 1 FROM ad_wallets WHERE wallet_id='WTEST'").fetchone())

    def test_backdated_repayment_respects_future_reversal(self):
        client="跨期测试"
        self.post("ads/accounts",dict(client=client,account_id="HIST",wallet_id="HIST",start_date="2026-01-01"))
        self.post("ads/advances",dict(ref="LOAN",client=client,date="2026-01-01",due="2026-01-31",amount=100))
        self.post("ads/deposits",dict(ref="CASH",client=client,received_on="2026-01-01",amount=100))
        self.post("ads/deposit-applications",dict(ref="USE",deposit_ref="CASH",applied_on="2026-01-02",
                  target_type="advance",target="LOAN",amount=100))
        self.post("ads/deposit-adjustments",dict(ref="UNDO",kind="reverse",deposit_ref="CASH",use_ref="USE",
                  day="2026-01-05",reason="客户改付"))
        payment=dict(ref="BANK",advance_ref="LOAN",amount=100)
        for day in ("2026-01-01","2026-01-03"):
            self.assertEqual(self.b.call("/api/ads/repayments",dict(payment,date=day))[0],400)
        rows=self.get("ads/advances?date=2026-01-04")["rows"]
        self.assertEqual(next(row["remaining"] for row in rows if row["ref"]=="LOAN"),0)
        valid=dict(payment,date="2026-01-05")
        self.post("ads/repayments",valid)
        self.assertTrue(self.post("ads/repayments",valid)["duplicate"])

    def test_quota_replay_and_cancel_release(self):
        with contextlib.closing(server.connect()) as db:
            import fulfillment
            used=fulfillment.used(db,"GR-001","TEA-001")
        self.post("trade/quotas",dict(group_code="GR-001",sku="TEA-001",capacity=used+1))
        order=dict(source_id="Q1",order_no="Q1",line_no="1",group_code="GR-001",sku="TEA-001",ordered_on=self.day,qty=1,status="待发货")
        first=self.post("trade/orders",order)
        self.assertTrue(self.post("trade/orders",order)["duplicate"])
        self.assertEqual(self.get("trade/quotas")["rows"][0]["remaining"],0)
        self.assertEqual(self.b.call("/api/trade/orders",dict(order,source_id="Q2",order_no="Q2"))[0],400)
        self.post("trade/status",dict(order_id=first["id"],status="已取消",occurred_on=self.day))
        self.assertEqual(self.get("trade/quotas")["rows"][0]["remaining"],1)

    def test_mistaken_dispatch_credit_is_single_and_audited(self):
        oid=self.create_order("WRONG-1")
        data=dict(order_id=oid,ref="UNDO1",occurred_on=self.day,reason="货仍在原仓",confirmed_unshipped=True,_actor="forged")
        self.post("trade/dispatch-reversals",data)
        self.assertTrue(self.post("trade/dispatch-reversals",data)["duplicate"])
        rec=self.get("trade/dispatch-reversals")["rows"][0]
        self.assertEqual(rec["actor"],"demo")
        row=self.get("trade/orders?order_no=WRONG-1")["rows"][0]
        self.assertEqual((row["net_sales_cents"],row["ar_cents"],row["ap_cents"]),(0,0,0))

    def test_reversal_restores_own_stock_once_and_rejects_post_count_correction(self):
        def balance():
            return next(r["on_hand"] for r in self.get("trade/stock")["rows"] if r["sku"] == "COF-001")
        start = balance()
        order = dict(source_id="MIS-1", order_no="MIS-1", line_no="1", group_code="GR-003",
                     sku="COF-001", ordered_on=self.day, qty=2, status="已发货")
        first = self.post("trade/orders", order)["id"]
        self.assertEqual(balance(), start - 2)
        reversal = dict(order_id=first, ref="C01", occurred_on=self.day, reason="仍在库",
                        confirmed_unshipped=True)
        self.post("trade/dispatch-reversals", reversal)
        self.post("trade/dispatch-reversals", reversal)
        self.assertEqual(balance(), start)
        second = self.post("trade/orders", dict(order, source_id="MIS-2", order_no="MIS-2"))["id"]
        self.post("trade/stock", dict(ref="COUNT", sku="COF-001", warehouse="自有仓", owner="本公司",
                                     occurred_on=self.day, quantity=start))
        self.assertEqual(self.b.call("/api/trade/dispatch-reversals",
            dict(reversal, order_id=second, ref="C02"))[0], 400)
        self.assertEqual(balance(), start)
        self.assertTrue(self.get("trade/orders?order_no=MIS-2")["rows"][0]["ar_cents"] > 0)

    def test_competing_groups_share_supplier_quota(self):
        import fulfillment
        with contextlib.closing(server.connect()) as db:
            existing = fulfillment.used(db, "GR-001", "TEA-001")
        self.post("trade/groups", dict(code="G2", name="另一团", client="另一客户", brand="岚山茶事",
            starts_on=self.day, ends_on=self.day, items=[dict(sku="TEA-001", name="冷萃茉莉茶",
            warehouse="品牌代发仓", kind="代发", retail_cents=9900, supply_cents=7000, cost_cents=5000)]))
        self.post("trade/stock", dict(ref="AVAILABLE", sku="TEA-001", warehouse="品牌代发仓",
            owner="岚山茶事", occurred_on=self.day, quantity=100))
        self.post("trade/quotas", dict(group_code="GR-001", sku="TEA-001", capacity=existing+60))
        self.assertEqual(self.b.call("/api/trade/quotas", dict(group_code="G2", sku="TEA-001", capacity=41))[0], 400)
        self.post("trade/quotas", dict(group_code="G2", sku="TEA-001", capacity=40))
        self.create_order("USE60", qty=60)
        self.assertEqual(self.b.call("/api/trade/orders", dict(source_id="OVER", order_no="OVER", line_no="1",
            group_code="GR-001", sku="TEA-001", ordered_on=self.day, qty=1))[0], 400)
        self.create_order("USE40", qty=40, group="G2")
        self.assertEqual([r["remaining"] for r in self.get("trade/quotas")["rows"]], [0, 0])

    def test_group_schedule_exports_only_its_group_after_cutoff(self):
        self.create_order("SCOPED")
        data=dict(group_code="GR-001",first_day=self.day,period_days=1,at_time="09:00",enabled=True)
        self.post("jobs/group-schedules",data)
        self.post("jobs/group-schedules",data)
        after=dt.datetime.combine(dt.date.fromisoformat(self.day)+dt.timedelta(days=1),dt.time(9),tzinfo=jobs.CST)
        with contextlib.closing(server.connect()) as db,db:
            jobs.execute_due(db,after-dt.timedelta(minutes=1))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM job_reports WHERE key LIKE 'group:%'").fetchone()[0],0)
            jobs.execute_due(db,after)
            jobs.execute_due(db,after)
            report=db.execute("SELECT id FROM job_reports WHERE key LIKE 'group:%'").fetchall()
            self.assertEqual(len(report),1)
        file=self.get("jobs/reports/%d/download"%report[0][0])
        xml=zipfile.ZipFile(io.BytesIO(base64.b64decode(file["content"]))).read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("SCOPED",xml)
        self.assertNotIn("GR-002",xml)

    def test_calendar_month_leap_day_and_one_time(self):
        data = dict(group_code="GR-001", first_day="2024-02-01", period_days=7,
                    at_time="09:00", enabled=True)
        self.post("jobs/group-schedules", dict(data, cadence="month"))
        self.post("jobs/group-schedules", dict(data, cadence="once"))
        self.assertEqual(self.b.call("/api/jobs/group-schedules",
            dict(data, cadence="month", first_day="2024-02-02"))[0], 400)
        after = dt.datetime(2024, 4, 1, 9, tzinfo=jobs.CST)
        with contextlib.closing(server.connect()) as db, db:
            jobs.execute_due(db, after)
            jobs.execute_due(db, after)
            dates = [tuple(r) for r in db.execute(
                "SELECT start_day,end_day FROM job_reports WHERE key LIKE 'group:%' ORDER BY end_day")]
            self.assertEqual(dates, [("2024-02-01", "2024-02-07"), ("2024-02-01", "2024-02-29"),
                                     ("2024-03-01", "2024-03-31")])
            self.assertEqual(db.execute("SELECT enabled FROM job_group_schedules WHERE cadence='once'").fetchone()[0], 0)

    def test_role_assignment_enforced_on_direct_and_bulk_routes(self):
        with contextlib.closing(server.connect()) as db,db:
            db.execute("INSERT INTO erp_users(name,password_hash,role) SELECT 'clerk',password_hash,'editor' FROM erp_users WHERE name='demo'")
        self.post("staff",dict(username="clerk",role="operations"))
        clerk=Browser()
        self.assertEqual(clerk.call("/api/login",dict(username="clerk",password=self.demo_password))[1]["role"],"operations")
        for path,body in [("trade/payments",{}),("jobs/import",{"kind":"payments"}),("ads/deposits",{}),("staff",{})]:
            self.assertEqual(clerk.call("/api/"+path,body)[0],403)
        self.assertEqual(clerk.call("/api/trade/claims")[0],200)
        self.post("staff",dict(username="clerk",role="finance"))
        self.assertEqual(clerk.call("/api/trade/claims")[0],401)
        self.assertEqual(clerk.call("/api/login",dict(username="clerk",password=self.demo_password))[1]["role"],"finance")
        self.assertEqual(clerk.call("/api/trade/quotas",{})[0],403)
