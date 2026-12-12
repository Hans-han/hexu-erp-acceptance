import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock
import ads
import advertiser_sync as adv
import jobs
import oceanengine_sync as agency
import stock_sync as stock
import trade

BASE = Path(__file__).parent


class NativeSourcesTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        for module in (trade, ads, jobs):
            module.init(self.db)
        self.cfg = json.loads((BASE/"advertiser.example.json").read_text())
        self.day = "2026-02-01"
        for row in self.cfg["accounts"]:
            ads.account(self.db,dict(account_id=row["id"],client="商家",wallet_id=row["wallet"],
                                     product=row["product"],start_date="2026-01-01"))
        self.db.commit()

    def test_capture_spend_revision_and_deny_cross_source(self):
        fetch = Mock(return_value={"code":0,"data":{"list":[{"stat_cost":"98.92"}]}})
        rows = adv.collect(self.cfg,"spend","sample",self.day,fetch)
        self.assertEqual(fetch.call_args[0][2]["start_date"],self.day)
        self.assertEqual(len(rows),1)
        adv.apply_rows(self.db,rows,"spend",False)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_spend").fetchone()[0],0)
        adv.apply_rows(self.db,rows,"spend",True)
        adv.apply_rows(self.db,rows,"spend",True)
        fetch.return_value["data"]["list"][0]["stat_cost"]="100.01"
        adv.apply_rows(self.db,adv.collect(self.cfg,"spend","sample",self.day,fetch),"spend",True)
        self.assertEqual(tuple(self.db.execute("SELECT spend,eligible FROM ad_spend").fetchone()),(10001,10001))
        with self.assertRaisesRegex(ValueError,"另一个"):
            agency.apply_snapshot(self.db,"account_id,date,spend,eligible\n10000001,2026-02-01,800,800",self.day,True)
        self.assertEqual(self.db.execute("SELECT spend FROM ad_spend").fetchone()[0],10001)

    def test_incomplete_duplicate_or_wrong_day_report_preserves_value(self):
        data = {"code":0,"data":{"list":[]}}
        fetch = lambda *args:data
        for records in [[],[{"stat_cost":0}]*2,[{"advertiser_id":99,"stat_cost":5}],[{"stat_cost":"8.013"}]]:
            data["data"]["list"] = records
            with self.assertRaises(ValueError):
                adv.collect(self.cfg,"spend","sample",self.day,fetch)
        self.cfg["qianchuan_spend"]["date"]="stat_date"
        data["data"]["list"]=[{"stat_cost":0,"stat_date":"2026-02-02"}]
        with self.assertRaisesRegex(ValueError,"日期"):
            adv.collect(self.cfg,"spend","sample",self.day,fetch)

    def test_account_balances_scoped_and_atomic_for_shared_wallet(self):
        used=[]
        def fetch(endpoint, token, params):
            used.append(endpoint)
            return {"code":0,"data":{"advertiser_id":params["advertiser_id"],"balance":"1234.56"}}
        rows = adv.collect(self.cfg,"balance","sample",fetcher=fetch)
        self.assertEqual(used,["qianchuan_balance","advertiser_balance"])
        with self.db:
            ads.account(self.db,dict(account_id="999",client="其它",wallet_id="示例广告钱包",start_date=self.day))
        with self.assertRaisesRegex(ValueError,"共享"):
            adv.apply_rows(self.db,rows,"balance",True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_wallets").fetchone()[0],0)
        adv.apply_rows(self.db,rows[:1],"balance",True)
        self.assertEqual(self.db.execute("SELECT balance FROM ad_wallets").fetchone()[0],123456)

    def test_jackyun_stock_independent_owner_snapshot_and_zero(self):
        cfg = json.loads((BASE/"stock.example.json").read_text())
        item = cfg["items"][0]
        group = dict(code="stocktest",name="团",client="客户",brand=item["owner"],
                     starts_on=self.day,ends_on=self.day,mechanism="",items=[
                         dict(sku=item["sku"],name="茶",warehouse=item["warehouse"],kind="代发",
                              retail_cents=1000,supply_cents=800,cost_cents=500)])
        trade.api(self.db,"POST","/groups",group,{})
        self.db.commit()
        row = dict(warehouseCode=item["warehouseCode"],skuBarcode=item["skuBarcode"],useQuantity=42)
        response = {"code":200,"result":{"data":{"goodsStockQuantity":[row]}}}
        fetched = Mock(return_value=response)
        rows=stock.collect(cfg,fetched)
        self.assertEqual(fetched.call_args[0][0]["warehouseCode"],item["warehouseCode"])
        stock.apply_rows(self.db,rows,False)
        self.assertEqual(self.db.execute("SELECT count(*) FROM job_stock_snapshots").fetchone()[0],0)
        stock.apply_rows(self.db,rows,True)
        stock.apply_rows(self.db,rows,True)
        self.assertEqual(self.db.execute("SELECT quantity FROM job_stock_snapshots").fetchone()[0],42)
        row["useQuantity"]=0
        stock.apply_rows(self.db,stock.collect(cfg,fetched),True)
        self.assertEqual(self.db.execute("SELECT quantity FROM job_stock_snapshots ORDER BY observed_at DESC").fetchone()[0],0)
        response["result"]["data"]["goodsStockQuantity"]=[]
        with self.assertRaisesRegex(ValueError,"唯一"):
            stock.collect(cfg,fetched)
        response["result"]["data"]["goodsStockQuantity"]=[{**row,"warehouseCode":"wrong"}]
        with self.assertRaisesRegex(ValueError,"不一致"):
            stock.collect(cfg,fetched)
