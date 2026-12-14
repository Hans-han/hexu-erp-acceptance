import base64
import csv
import io
import sqlite3
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree as ET

import ads
import jobs
import oceanengine_sync
import trade
from notifications import sheet_rows


class JobsTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        for module in (trade,ads,jobs):
            module.init(self.db)
        ads.api(self.db,"POST","/accounts",{"account_id":"100","client":"A店","wallet_id":"W1","start_date":"2026-01-01"},{})
        self.db.commit()

    def test_excel_columns_after_z(self):
        headers = [str(i) for i in range(703)]
        with zipfile.ZipFile(io.BytesIO(jobs.xlsx(headers, [headers]))) as book:
            sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
        refs = [cell.attrib["r"] for cell in sheet.findall(".//{*}row")[1]]
        self.assertEqual([refs[i] for i in (25, 26, 51, 52, 701, 702)],
                         ["Z2", "AA2", "AZ2", "BA2", "ZZ2", "AAA2"])

    def tearDown(self):
        self.db.close()

    def test_bad_row_rolls_back_whole_file(self):
        csv="account_id,date,spend,eligible\n100,2026-02-01,9900,9000\nunknown,2026-02-01,12,12"
        with self.assertRaisesRegex(ValueError,"第 3 行"):
            jobs.import_rows(self.db,"spend",csv)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ad_spend").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM job_imports").fetchone()[0],0)

    def test_file_replay_and_source_day_correction(self):
        data="\ufeffaccount_id,date,spend,eligible\r\n100,2026-02-01,9900,9000\r\n"
        first=jobs.import_rows(self.db,"spend",data)
        replay=jobs.import_rows(self.db,"spend",data.lstrip("\ufeff").replace("\r\n","\n"))
        self.assertEqual(first["id"],replay["id"])
        self.assertTrue(replay["duplicate"])
        jobs.import_rows(self.db,"spend",data.replace("9900","10000"))
        self.assertEqual(tuple(self.db.execute("SELECT COUNT(*),SUM(spend) FROM ad_spend").fetchone()),(1,10000))

    def test_order_report_real_workbook_and_untrusted_strings(self):
        trade.seed(self.db)
        data=jobs.template("orders")["text"].replace("EXAMPLE-ORDER,","=HYPERLINK(),")
        self.assertEqual(jobs.import_rows(self.db,"orders",data)["count"],1)
        today=jobs.now().date().isoformat()
        rid=jobs.generate(self.db,"orders",today,today)
        dl=jobs.api(self.db,"GET","/reports/%s/download"%rid,{}, {})
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(dl["content"]))) as book:
            sheet=ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
            self.assertIn("=HYPERLINK()","".join(sheet.itertext()))
            self.assertFalse(sheet.findall(".//{*}f"))

    def test_ads_export_uses_real_wallet_day_and_current_month_boundary(self):
        ads.api(self.db,"POST","/wallets",{"wallet_id":"W1","date":"2026-01-29","balance":10100},{})
        raw,count=jobs.report_data(self.db,"ads","2026-01-31","2026-01-31","2026-02-01")
        self.assertEqual(count,1)
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            sheet=ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
            cells=sheet.findall(".//{*}row")[1].findall("{*}c")
            self.assertEqual(["".join(c.itertext()) for c in cells[:4]],["2026-01-31","2026-02-01","2026-01-29","0.0"])

    def test_job_retry_and_schedule_idempotency(self):
        clock=datetime(2026,2,2,9,10,tzinfo=jobs.CST)
        self.db.execute("UPDATE job_schedules SET next_day='2026-02-02',enabled=(kind='ads')")
        with mock.patch.object(jobs,"now",return_value=clock):
            with mock.patch.object(jobs,"report_data", side_effect=ValueError("暂时失败")):
                self.assertEqual(jobs.execute_due(self.db,clock),[])
            self.assertEqual(jobs.execute_due(self.db,clock+timedelta(minutes=2)),[])
            self.assertEqual(len(jobs.execute_due(self.db,clock+timedelta(minutes=6))),1)
        self.assertEqual(jobs.execute_due(self.db,clock+timedelta(minutes=7)),[])
        r=self.db.execute("SELECT attempts,state,start_day,end_day FROM job_reports").fetchone()
        self.assertEqual(tuple(r),(2,"完成","2026-02-01","2026-02-01"))

    def scheduled(self, cutoff):
        issue = (jobs.parse_day(cutoff)+timedelta(days=1)).isoformat()
        return jobs.generate(self.db,"ads",cutoff,cutoff,"ads:"+issue,issue)

    def version_data(self,rid):
        raw=self.db.execute("SELECT payload FROM job_reports WHERE id=?",(rid,)).fetchone()[0]
        return {r["客户"]:r for r in sheet_rows(raw)}

    def test_late_spend_revises_month_and_cross_month_average_only(self):
        for i in range(38):
            day=(jobs.parse_day("2026-01-01")+timedelta(days=i)).isoformat()
            ads.spend_row(self.db,dict(account_id="100",date=day,spend=100,eligible=100))
        ids=[self.scheduled(cutoff) for cutoff in
             ("2026-01-10","2026-01-30","2026-01-31","2026-02-01","2026-02-06","2026-02-07")]
        manual=jobs.generate(self.db,"ads","2026-01-31","2026-01-31")
        original=jobs.api(self.db,"GET",f"/reports/{ids[2]}/download",{}, {})
        ads.spend_row(self.db,dict(account_id="100",date="2026-01-11",spend=200,eligible=200))
        ads.spend_row(self.db,dict(account_id="100",date="2026-01-31",spend=800,eligible=800))
        updated=jobs.revise_dirty(self.db,jobs.now())
        self.assertCountEqual([r[0] for r in self.db.execute("SELECT origin_id FROM job_reports WHERE revision=2")],
                              ids[1:-1])
        self.assertEqual(len(updated),4)
        jan31=self.db.execute("SELECT id FROM job_reports WHERE origin_id=?",(ids[2],)).fetchone()[0]
        feb1=self.db.execute("SELECT id FROM job_reports WHERE origin_id=?",(ids[3],)).fetchone()[0]
        self.assertEqual(float(self.version_data(jan31)["A店"]["消耗截止日所属月累计（元）"]),39)
        self.assertEqual(float(self.version_data(feb1)["A店"]["近七日日均消耗（元）"]),2)
        self.assertEqual(float(self.version_data(manual)["A店"]["当日消耗（元）"]),1)
        self.assertEqual(jobs.api(self.db,"GET",f"/reports/{ids[2]}/download",{}, {}),original)
        history=jobs.api(self.db,"GET",f"/reports/{jan31}/history",{}, {})["versions"]
        self.assertEqual([(r["id"],r["revision"]) for r in history],[(jan31,2),(ids[2],1)])
        self.assertIn("V2.xlsx",jobs.api(self.db,"GET",f"/reports/{jan31}/download",{}, {})["filename"])
        ads.spend_row(self.db,dict(account_id="100",date="2026-01-31",spend=800,eligible=30))
        jobs.init(self.db)
        self.assertEqual(jobs.revise_dirty(self.db,jobs.now()),[])

    def test_late_wallet_latest_only_and_fair_shared_allocation(self):
        ads.api(self.db,"POST","/accounts",{"account_id":"101","client":"B店","wallet_id":"W1",
                                           "start_date":"2026-01-01"},{})
        for day,balance in [("2026-01-30",10000),("2026-02-03",20000)]:
            ads.wallet_snapshot(self.db,dict(wallet_id="W1",date=day,balance=balance))
        ids=[self.scheduled(cutoff) for cutoff in ["2026-01-29","2026-01-31","2026-02-02"]]
        self.assertEqual(self.version_data(ids[1])["A店"]["可用余额（元）"],"")
        ads.wallet_allocation(self.db,dict(wallet_id="W1",effective_on="2026-01-31",
                                          shares={"A店":2000,"B店":8000},reference="共同确认单"))
        self.assertEqual(len(jobs.revise_dirty(self.db,jobs.now())),2)
        ads.wallet_snapshot(self.db,dict(wallet_id="W1",date="2026-02-01",balance=12000))
        updated=jobs.revise_dirty(self.db,jobs.now())
        self.assertEqual(len(updated),1)
        r=self.db.execute("SELECT origin_id,revision FROM job_reports WHERE id=?",(updated[0],)).fetchone()
        self.assertEqual(tuple(r),(ids[1],3))
        self.assertEqual([float(row["可用余额（元）"]) for row in self.version_data(updated[0]).values()],[24,96])

    def test_schedule_lag_and_atomic_recovery_after_rollback(self):
        moment=datetime(2026,2,2,9,10,tzinfo=jobs.CST)
        self.db.execute("UPDATE job_schedules SET next_day='2026-02-02',enabled=(kind='ads')")
        settings=dict(kind="ads",enabled=True,at_time="09:05",lag_days=2)
        jobs.api(self.db,"POST","/schedule",settings,{})
        with self.assertRaises(ValueError):
            jobs.api(self.db,"POST","/schedule",dict(settings,lag_days=True),{})
        self.assertEqual(jobs.execute_due(self.db,moment-timedelta(minutes=6)),[])
        rid=jobs.execute_due(self.db,moment)[0]
        self.assertEqual(tuple(self.db.execute("SELECT end_day,issue_day FROM job_reports WHERE id=?",(rid,)).fetchone()),
                         ("2026-01-31","2026-02-02"))
        ads.spend_row(self.db,dict(account_id="100",date="2026-01-31",spend=8900,eligible=8900))
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")
        first=jobs.revise_dirty(self.db,moment)
        self.db.rollback()  # worker interruption before commit leaves the change queued
        self.assertEqual(jobs.revise_dirty(self.db,moment),first)
        self.assertEqual(len(first),1)
        self.assertEqual(jobs.revise_dirty(self.db,moment),[])

    def test_legacy_schedule_and_report_migration_preserves_archives(self):
        payload,_=jobs.report_data(self.db,"ads","2026-02-01","2026-02-01","2026-02-02")
        with sqlite3.connect(":memory:") as old:
            old.row_factory=sqlite3.Row
            ads.init(old)
            old.executescript("""
                CREATE TABLE job_reports(id INTEGER PRIMARY KEY, kind TEXT, start_day TEXT, end_day TEXT,
                    key TEXT UNIQUE,state TEXT,reason TEXT DEFAULT '',stamp TEXT,attempts INTEGER DEFAULT 1,
                    count INTEGER DEFAULT 0,payload BLOB,party TEXT DEFAULT '');
                CREATE TABLE job_schedules(kind TEXT PRIMARY KEY,at_time TEXT,enabled INTEGER,next_day TEXT);
                INSERT INTO job_schedules VALUES('ads','07:45',1,'2026-02-03');
                CREATE TABLE notify_delivery(report_id INTEGER PRIMARY KEY,day TEXT,status TEXT,attempts INTEGER,updated TEXT);
            """)
            old.execute("""INSERT INTO job_reports(kind,start_day,end_day,key,state,stamp,payload)
                VALUES('ads','2026-02-01','2026-02-01','ads:2026-02-02','完成','2026-02-02',?)""",(payload,))
            jobs.init(old)
            self.assertEqual(tuple(old.execute("SELECT at_time,lag_days FROM job_schedules WHERE kind='ads'").fetchone()),("07:45",1))
            # Missing source account in the restored fixture means current report differs.
            self.assertEqual(jobs.revise_dirty(old,jobs.now()),[2])
            jobs.init(old)
            self.assertEqual(jobs.revise_dirty(old,jobs.now()),[])
            self.assertEqual(old.execute("SELECT payload FROM job_reports WHERE id=1").fetchone()[0],payload)
            self.assertEqual([v["revision"] for v in jobs.api(old,"GET","/reports/1/history",{}, {})["versions"]],[2,1])

    def test_failed_manual_run_retry_reuses_same_report(self):
        with mock.patch.object(jobs,"report_data",side_effect=ValueError("源数据暂不可用")):
            rid = jobs.generate(self.db,"orders","2026-02-01","2026-02-01")
        route = "/reports/%s/retry" % rid
        for _ in range(2):
            self.assertEqual(jobs.api(self.db,"POST",route,{},{}),{"id":rid,"state":"完成","reason":""})
        self.assertEqual(tuple(self.db.execute("SELECT COUNT(*),SUM(attempts) FROM job_reports").fetchone()),(1,2))

    def test_feed_picks_up_account_before_spend(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)
            for name in ["accounts","spend"]:
                (p/name).mkdir()
            (p/"accounts/a.csv").write_text("account_id,client,wallet_id,start_date\n200,B店,w,2026-02-01",encoding="utf-8")
            (p/"spend/a.csv").write_text("account_id,date,spend,eligible\n200,2026-02-01,111,110",encoding="utf-8")
            jobs.scan_feed(self.db,temp)
            jobs.scan_feed(self.db,temp)
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM job_imports").fetchone()[0],2)

    def test_scoped_statement_hides_other_party_prices_and_honors_dates(self):
        for group,client,brand in [("G1","北店","本源"),("G2","南店","南厂")]:
            trade.create_group(self.db,{"code":group,"name":"试点团"+group,"client":client,"brand":brand,
                "starts_on":"2026-01-01","ends_on":"2026-02-28","mechanism":"包邮",
                "items":[{"sku":"X","name":"青茶","supply_cents":7000,"cost_cents":4578,
                          "warehouse":"代发","kind":"代发"}]})
            order = trade.enter_order(self.db,{"source_id":"SO-"+group,"order_no":"SO-"+group,"line_no":"1",
                "group_code":group,"sku":"X","qty":10,"ordered_on":"2026-01-31","status":"已发货","supply_total_cents":70001})
            trade.enter_refund(self.db,{"source_id":"RE-"+group,"order_id":order["id"],"qty":1,"occurred_on":"2026-02-01"})
            trade.enter_payment(self.db,{"ref":"P1-"+group,"side":"ar","order_id":order["id"],"amount":32000,"paid_on":"2026-02-02"})
            trade.enter_payment(self.db,{"ref":"P2-"+group,"side":"ar","order_id":order["id"],"amount":5000,"paid_on":"2026-02-10"})
        with self.assertRaisesRegex(ValueError,"往来单位"):
            jobs.generate(self.db,"customer","2026-02-01","2026-02-02",party="%")
        for kind,party,excluded in [("customer","北店","品牌约定结算单价"),("brand","本源","供货单价")]:
            rid=jobs.generate(self.db,kind,"2026-02-01","2026-02-02",party=party)
            result=jobs.api(self.db,"GET","/reports/%s/download"%rid,{}, {})
            self.assertIn(party,result["filename"])
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(result["content"]))) as book:
                sheet=ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
                text="".join(sheet.itertext())
                for private in (excluded,"SO-G2","南店","南厂","P2-G1"):
                    self.assertNotIn(private,text)
                if kind=="customer":
                    self.assertNotIn("45.78",text)
                    self.assertIn("P1-G1",text)
                    cells=sheet.findall(".//{*}row")[-1].findall("{*}c")
                    self.assertEqual(cells[11].find("{*}v").text,"310.01")
                else:
                    self.assertNotIn("P1-G1",text)
                    self.assertIn("45.78",text)

    def test_partner_snapshot_replay_rejects_stale_and_conflicting_values(self):
        trade.seed(self.db)
        stamp=jobs.now()-timedelta(minutes=2)
        header="ref,sku,warehouse,owner,observed_at,quantity\n"
        def snapshot(ref,time,qty,sku="TEA-001",wh="品牌代发仓",owner="岚山茶事"):
            return f"{ref},{sku},{wh},{owner},{time.isoformat(timespec='seconds')},{qty}\n"
        first=header+snapshot("SN-1",stamp,200)
        self.assertEqual(jobs.import_rows(self.db,"stock",first)["count"],1)
        self.assertTrue(jobs.import_rows(self.db,"stock",first)["duplicate"])
        jobs.import_rows(self.db,"stock",header+snapshot("SN-copy",stamp,200))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tr_stock_moves WHERE ref LIKE 'stock:feed/%'").fetchone()[0],1)
        for raw in [header+snapshot("SN-1",stamp,201),header+snapshot("SN-2",stamp,201),
                    header+snapshot("SN-0",stamp-timedelta(seconds=1),99),
                    header+snapshot("OWN",stamp,8,"COF-001","自有仓","本公司")]:
            with self.assertRaises(ValueError):
                jobs.import_rows(self.db,"stock",raw)
        self.assertEqual(trade.stock_level(self.db,"TEA-001","品牌代发仓","岚山茶事")["on_hand"],200)

    def test_refund_source_ids_and_atomic_failure(self):
        trade.seed(self.db)
        text=jobs.template("refunds")["text"]
        broken=text+text.splitlines()[1].replace("EX-RETURN-001-1","EX-RETURN-002-1").replace("DX-11002-1","UNKNOWN")+"\n"
        before=self.db.execute("SELECT COUNT(*) FROM tr_refunds").fetchone()[0]
        with self.assertRaisesRegex(ValueError,"第 3 行"):
            jobs.import_rows(self.db,"refunds",broken)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tr_refunds").fetchone()[0],before)
        jobs.import_rows(self.db,"refunds",text)
        jobs.import_rows(self.db,"refunds",text+"\n")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM tr_refunds").fetchone()[0],before+1)

    def test_retail_import_with_historical_refund_and_conflicted_batch(self):
        trade.seed(self.db)
        day=jobs.now().date().isoformat()
        ids={}
        for source in ("pending-one","pending-two"):
            ids[source]=trade.enter_order(self.db,dict(source_id=source,order_no=source,line_no="1",
                                       group_code="GR-001",sku="TEA-001",qty=3,ordered_on=day))["id"]
        trade.enter_refund(self.db,dict(source_id="return-1",order_id=ids["pending-one"],occurred_on=day,qty=1))
        header="order_source_id,retail_total_cents\n"
        with self.assertRaisesRegex(ValueError,"历史售后"):
            jobs.import_rows(self.db,"retail",header+"pending-one,9001\n")
        buf=io.StringIO()
        writer=csv.writer(buf)
        writer.writerows([jobs.FIELDS["retail"],["pending-one",9001,"",'{"return-1":2900}']])
        result=jobs.import_rows(self.db,"retail",buf.getvalue())
        self.assertEqual(result["count"],1)
        self.assertTrue(jobs.import_rows(self.db,"retail",buf.getvalue())["duplicate"])
        jobs.import_rows(self.db,"retail",buf.getvalue()+"\n")
        with self.assertRaisesRegex(ValueError,"不同"):
            jobs.import_rows(self.db,"retail",header+"pending-two,6000\npending-one,8900\n")
        self.assertIsNone(self.db.execute("SELECT retail_total_cents FROM tr_lines WHERE source_id='pending-two'").fetchone()[0])
        row=self.db.execute("SELECT retail_cents,retail_total_cents,net_sales_cents FROM tr_lines WHERE source_id='pending-one'").fetchone()
        self.assertEqual(tuple(row),(None,9001,6101))
        with self.assertRaisesRegex(ValueError,"不同"):
            jobs.import_rows(self.db,"retail",buf.getvalue().replace("2900","3100"))
        with tempfile.TemporaryDirectory() as folder:
            feed=Path(folder)/"retail"
            feed.mkdir()
            (feed/"third-party.csv").write_text(header+"pending-two,6000\n",encoding="utf-8")
            jobs.scan_feed(self.db,folder)
            self.assertEqual(self.db.execute("SELECT retail_cents FROM tr_lines WHERE source_id='pending-two'").fetchone()[0],2000)

    def test_voucher_group_atomic_dedupe_and_wrong_side(self):
        trade.seed(self.db)
        text=jobs.template("payments")["text"]
        rows=text.splitlines()
        jobs.import_rows(self.db,"payments",text)
        jobs.import_rows(self.db,"payments","\n".join([rows[0],rows[2],rows[1]])+"\n")
        self.assertEqual(tuple(self.db.execute("SELECT COUNT(*),SUM(amount) FROM tr_payments WHERE voucher='EX-BANK-001'").fetchone()),(2,300))
        for bad in [text.replace("EX-BANK-001","NEW-BANK").replace("DX-11003-1","UNKNOWN"),
                    text.replace("EX-BANK-001","NEW-BANK").replace("青禾优选","错配客户"),
                    text.replace("EX-BANK-001","NEW-BANK").replace("normal,300","normal,301"),
                    text.replace("EX-BANK-001","NEW-BANK").replace("ar,青禾优选","ap,青禾优选")]:
            with self.assertRaises(ValueError):
                jobs.import_rows(self.db,"payments",bad)
        self.assertFalse(self.db.execute("SELECT 1 FROM tr_vouchers WHERE ref='NEW-BANK'").fetchone())

    def test_brand_payment_and_reverse_credit(self):
        trade.seed(self.db)
        today=jobs.now().date().isoformat()
        # DX-11001-1 was already paid by the demo brand. A refund creates a 5000-fen credit.
        jobs.import_rows(self.db,"refunds",f"source_id,order_source_id,occurred_on,qty\nREF-REV,DX-11001-1,{today},1")
        raw=f"ref,side,party,paid_on,order_source_id,amount,direction\nREV-1,ap,岚山茶事,{today},DX-11001-1,5000,reverse"
        jobs.import_rows(self.db,"payments",raw)
        self.assertEqual(self.db.execute("SELECT amount FROM tr_vouchers WHERE ref='REV-1'").fetchone()[0],-5000)
        with self.assertRaises(ValueError):
            jobs.import_rows(self.db,"payments",raw.replace("REV-1","REV-2"))

    def test_finance_feed_imports_in_dependency_order(self):
        trade.seed(self.db)
        with tempfile.TemporaryDirectory() as dest:
            root=Path(dest)
            for kind in ("stock","refunds","payments"):
                (root/kind).mkdir()
                (root/kind/"batch.csv").write_text(jobs.template(kind)["text"],encoding="utf-8")
            jobs.scan_feed(self.db,dest)
            jobs.scan_feed(self.db,dest)
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM job_imports").fetchone()[0],3)
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM job_feed_failures").fetchone()[0],0)

    def test_fangzhou_units_and_explicit_missing_zero(self):
        def fetch(*args):
            return {"code":0,"data":{"data":[{"advertiser_id":100,"stat_cost":"500.25","cash_cost":"12.34"}]}}
        args=("9","token",["100","200"],"2026-02-01","cash_cost",fetch)
        with self.assertRaises(ValueError):
            oceanengine_sync.collect(*args,unit="yuan")
        parsed=list(csv.DictReader(io.StringIO(oceanengine_sync.collect(*args,unit="yuan",allow_zero_missing=True))))
        self.assertEqual([(r["spend"],r["eligible"]) for r in parsed],[("50025","1234"),("0","0")])
        with self.assertRaises(ValueError):
            oceanengine_sync.collect(*args,allow_zero_missing=True)
        partial=lambda *a: {"code":0,"data":{"data":[],"has_more":True}}
        with self.assertRaises(ValueError):
            oceanengine_sync.collect(*args[:-1],partial,allow_zero_missing=True)

    def test_native_connector_explicit_account_scope_and_metric(self):
        def fetch(agent,token,ids,day):
            return {"code":0,"data":{"data":[{"agent_id":9,"advertiser_id":100,"stat_cost":230,"cash_cost":190}]}}
        text=oceanengine_sync.collect("9","token",["100"],"2026-02-01","cash_cost",fetch)
        preview=oceanengine_sync.apply_snapshot(self.db,text,"2026-02-01")
        self.assertEqual(preview["eligible_cents"],190)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ad_spend").fetchone()[0],0)
        oceanengine_sync.apply_snapshot(self.db,text,"2026-02-01",apply=True)
        self.assertEqual(tuple(self.db.execute("SELECT spend,eligible FROM ad_spend").fetchone()),(230,190))
        for ids,field in [(["100","200"],"cash_cost"),(["100"],"guess")]:
            with self.assertRaises(ValueError):
                oceanengine_sync.collect("9","token",ids,"2026-02-01",field,fetch)


if __name__=="__main__":
    unittest.main()
