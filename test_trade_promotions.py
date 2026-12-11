import sqlite3
import unittest
from unittest.mock import patch

import promotions
import trade


class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        trade.init(self.db)
        item=dict(sku="TEA",name="冷萃茶",warehouse="品牌仓",kind="代发",
                  retail_cents=1000,supply_cents=600,cost_cents=500)
        self.group=dict(code="G",name="春季团",client="下游",brand="茶厂",starts_at="2026-03-01T01:30Z",
                        ends_at="2026-03-03T19:00:00+08:00",items=[item,dict(item,sku="CUP",name="杯子",
                        warehouse="公司仓",kind="自有"),dict(item,sku="MISSING",retail_cents=None)])
        self.post("/groups",self.group)
        self.post("/stock",dict(sku="CUP",owner="本公司",warehouse="公司仓",occurred_on="2026-02-28",
                                ref="count-1",quantity=10))
        self.spec=dict(buy_qty=2,gift_qty=1,gift_sku="CUP",gift_payer="品牌",
                       spend_threshold_cents=3000,discount_cents=101,discount_payer="下游客户",
                       bundle_qty=3,bundle_price_cents=2800,bundle_payer="本公司",
                       free_ship_qty=4,shipping_payer="品牌",note="账期内部备注")
        self.offer=dict(group_code="G",sku="TEA",effective_at="2026-03-01T09:30",rules=self.spec)

    def post(self,path,data):
        with self.db:
            return trade.api(self.db,"POST",path,data,{})

    def get(self,path,**query):
        return trade.api(self.db,"GET",path,{},query)

    def sell(self,line,qty=2,stamp="2026-03-02T10:30",**kwargs):
        data=dict(group_code="G",sku="TEA",source_id=line,order_no="sale-1",line_no=line,
                  ordered_at=stamp,qty=qty,retail_total_cents=qty*1000)
        data.update(kwargs)
        return self.post("/orders",data)["id"]

    def quote(self,id_):
        return self.get("/order-mechanisms",order_id=id_)

    def test_precise_window_inclusive_boundaries_date_only_and_legacy_migration(self):
        v1=self.post("/rules",self.offer)
        self.assertEqual(v1["version"],1)
        self.assertIn("下游客户",v1["summary"])
        self.assertNotIn("账期",v1["public_summary"])
        self.assertNotIn("承担",v1["public_summary"])
        for t,status in (("2026-03-01T09:29:59","待开团"),("2026-03-01T09:30:00","进行中"),
                         ("2026-03-03T19:00:00","进行中"),("2026-03-03T19:00:01","已结束")):
            with patch.object(promotions,"now",return_value=t):
                g=self.get("/groups")["rows"][0]
                self.assertEqual((g["status"],g["starts_at"]),(status,"2026-03-01T09:30:00"))
        early=self.sell("a",stamp="2026-03-01T01:29:59Z")
        boundary=self.sell("b",stamp="2026-03-01T01:30:00Z")
        unknown=self.sell("c",stamp=None,ordered_on="2026-03-03")
        self.assertEqual([self.quote(i)["state"] for i in (early,boundary,unknown)],["团期外","已匹配","待补下单时分"])
        result=self.post("/order-time",dict(order_id=unknown,ordered_at="2026-03-03T19:00"))
        self.assertEqual(result["offer"]["version"],1)
        with self.assertRaisesRegex(ValueError,"不一致"):
            self.post("/order-time",dict(order_id=unknown,ordered_at="2026-03-03T20:00"))
        self.post("/window",dict(group_code="G",starts_at="2026-03-01T11:00",ends_at="2026-03-06T10:00"))
        self.assertEqual(self.quote(boundary)["offer"]["version"],1)
        with self.assertRaises(ValueError):
            self.post("/window",dict(group_code="G",starts_on="2026-03-06",ends_on="2026-03-05"))
        self.db.execute("DELETE FROM tr_promo_orders WHERE order_id=?",(boundary,))
        trade.init(self.db)
        self.assertEqual(self.quote(boundary)["state"],"历史未留存")
        self.assertIsNone(self.quote(boundary)["offer"])
        self.assertEqual(self.quote(unknown)["offer"]["version"],1)

    def test_split_lines_unknown_retail_new_versions_and_immutable_replay(self):
        v1=self.post("/rules",self.offer)
        self.assertEqual(self.post("/rules",self.offer)["id"],v1["id"])
        first=self.sell("a",retail_total_cents=1900)
        second=self.sell("b",retail_total_cents=1800)
        self.sell("c",qty=9,status="已取消")
        self.sell("d",qty=2,sku="MISSING")
        self.sell("e",qty=1,order_no="sale-2")
        q=self.quote(first)
        self.assertEqual([q[k] for k in ("qty","listed_total","bundle_discount","discount","quoted","actual",
                                         "gift_expected","free_shipping")],[4,4000,200,101,3699,3700,2,True])
        self.assertEqual(self.quote(second)["quoted"],q["quoted"])
        self.post("/refunds",dict(order_id=first,source_id="ret-1",occurred_on="2026-03-03",qty=1))
        self.assertEqual(self.quote(first)["returned_qty"],1)
        self.assertEqual(self.quote(first)["quoted"],3699)
        self.assertEqual(self.get("/orders",sku="TEA")["rows"][-1]["net_sales_cents"],950)
        v2=self.post("/rules",dict(self.offer,effective_at="2026-03-02T12:00",rules=dict(free_ship_cents=1500)))
        self.assertEqual(v2["version"],2)
        newest=self.sell("f",stamp="2026-03-02T12:00",retail_total_cents=None)
        self.assertEqual(self.quote(newest)["qty"],2)
        self.assertTrue(self.quote(newest)["free_shipping"])
        self.assertIsNone(self.quote(newest)["actual"])
        self.assertEqual(self.quote(first)["offer"]["id"],v1["id"])
        self.assertEqual(self.sell("a",retail_total_cents=1900),first)
        with self.assertRaisesRegex(ValueError,"另一个版本"):
            self.post("/rules",dict(self.offer,rules={}))
        with self.assertRaisesRegex(ValueError,"晚于"):
            self.post("/rules",dict(self.offer,effective_at="2026-03-02T08:00"))
        self.assertEqual(len(self.get("/rules",group_code="G",sku="TEA")["rows"]),2)

    def test_gift_shipping_stock_and_settlement_idempotence_existing_import_and_returns(self):
        self.post("/rules",self.offer)
        first=self.sell("first",qty=6)
        gift=dict(order_id=first,mode="issue",gift_source_id="gift-1",line_no="gift-1",qty=2,
                  ordered_on="2026-03-02",supply_total_cents=0,cost_total_cents=120)
        stock=lambda:self.get("/stock")["rows"][0]["on_hand"]
        self.assertEqual(stock(),10)
        shipment=self.post("/gifts",gift)
        self.assertTrue(self.post("/gifts",gift)["duplicate"])
        gline=self.get("/orders",sku="CUP")["rows"][0]
        self.assertEqual((stock(),gline["ar_cents"],gline["ap_cents"],gline["line_role"]),(8,0,120,"gift"))
        self.assertEqual(self.quote(shipment["id"])["trigger_id"],first)
        with self.assertRaisesRegex(ValueError,"超过"):
            self.post("/gifts",dict(gift,gift_source_id="too-many",line_no="too-many"))
        self.assertEqual(stock(),8)
        # A zero-charge line already imported from the source is linked without shipping it twice.
        existing=self.sell("gift-2",sku="CUP",qty=1,retail_total_cents=0)
        self.assertEqual(stock(),7)
        self.post("/gifts",dict(order_id=first,mode="link",gift_source_id="gift-2"))
        self.assertEqual(self.quote(first)["gift_remaining"],0)
        self.assertEqual(stock(),7)
        self.post("/refunds",dict(order_id=existing,source_id="gift-ret",occurred_on="2026-03-03",qty=1,restock=1))
        self.assertEqual(stock(),8)
        cup=next(i for i in self.get("/groups")["rows"][0]["items"] if i["sku"]=="CUP")
        self.assertEqual((cup["orders"],cup["qty"],cup["gift_qty"]),(0,0,2))
        self.assertEqual(self.quote(first)["gifts"][1]["refunded_qty"],1)

    def test_customer_sku_rollup_preserves_brand_identity_and_open_balances(self):
        first=self.sell("a")
        for code,brand in (("G2","茶厂"),("G3","另一品牌")):
            self.post("/groups",dict(self.group,code=code,brand=brand,items=[self.group["items"][0]]))
            self.sell(code,group_code=code,qty=1)
        self.post("/payments",dict(side="ar",order_id=first,ref="paid",paid_on="2026-03-02",amount=100))
        row=self.get("/client-performance")["rows"][0]
        self.assertEqual([row[k] for k in ("groups","orders","net_qty","sales","balance")],[3,3,4,4000,2300])
        self.assertEqual(len(row["campaigns"]),3)
        same_brand=next(i for i in row["items"] if i["brand"]=="茶厂" and i["sku"]=="TEA")
        self.assertEqual((same_brand["groups"],same_brand["orders"],same_brand["sales"]),(2,2,3000))
        self.assertEqual(len([i for i in row["items"] if i["sku"]=="TEA"]),2)

    def test_ambiguous_sibling_needs_time_before_gift_issue(self):
        self.post("/rules",self.offer)
        known=self.sell("a",stamp="2026-03-01T09:45")
        unknown=self.sell("b",stamp=None,ordered_on="2026-03-01")
        self.assertEqual(self.quote(known)["unresolved_lines"],1)
        gift=dict(mode="issue",order_id=known,gift_source_id="gift",line_no="gift",
                  ordered_on="2026-03-01",qty=1,supply_total_cents=0,cost_total_cents=0)
        with self.assertRaisesRegex(ValueError,"待补"):
            self.post("/gifts",gift)
        self.assertFalse(self.get("/orders",sku="CUP")["rows"])
        self.post("/order-time",{"order_id":unknown,"ordered_at":"2026-03-01T09:45"})
        self.assertEqual(self.quote(known)["unresolved_lines"],0)
        self.assertFalse(self.post("/gifts",gift)["duplicate"])

    def test_missing_catalog_price_zero_amount_incomplete_config_and_no_auto_debits(self):
        for invalid in ({"gift_sku":"CUP"},{"buy_qty":1,"gift_qty":1,"gift_sku":"absent"},
                        {"discount_cents":1},{"free_ship_qty":2,"free_ship_cents":200},
                        {"bundle_qty":2},{"shipping_payer":"他人"}):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                self.post("/rules",dict(self.offer,rules=invalid))
        self.post("/rules",dict(self.offer,sku="MISSING",rules=dict(spend_threshold_cents=1000,discount_cents=50,
                                                                     free_ship_cents=200)))
        row=self.sell("m",sku="MISSING",retail_total_cents=0)
        q=self.quote(row)
        self.assertEqual(q["actual"],0)
        for k in ("listed_total","discount","quoted","free_shipping"):
            self.assertIsNone(q[k])
        self.assertEqual(self.get("/orders",sku="MISSING")["rows"][0]["ar_cents"],1200)
        with self.assertRaisesRegex(ValueError,"实付合计须明确为零"):
            self.sell("bad",sku="CUP",line_role="gift")
