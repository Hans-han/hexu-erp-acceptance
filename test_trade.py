import sqlite3
import unittest

import trade


class DistributionTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        trade.init(self.db)
        self.item = dict(sku="A", name="茶", warehouse="品牌仓", kind="代发",
                         retail_cents=9900,supply_cents=7000,cost_cents=5000)
        self.group = dict(code="G1", name="试点团", client="客户甲", brand="品牌甲", starts_on="2026-11-01",
                          ends_on="2026-11-30", mechanism="含税包邮", items=[self.item])
        self.post("/groups", self.group)
        self.order = dict(source_id="web-1",order_no="T1",line_no="1",group_code="G1",sku="A",ordered_on="2026-11-28",
                          qty=10,retail_cents=9900)

    def post(self,path,data):
        with self.db:
            return trade.api(self.db,"POST",path,data,{})

    def get(self,path,**query):
        return trade.api(self.db,"GET",path,{},query)

    def test_board_counts_before_limit_and_removes_reversed_dispatch(self):
        self.assertEqual(self.get("/orders",board="1")["claims"], {"total":0,"rows":[]})
        for i in range(11):
            self.post("/orders",dict(self.order,source_id=str(i),order_no=f"O{i}",
                                     status="待发货" if i==0 else "已发货"))
        self.db.execute("INSERT INTO tr_dispatch_errors SELECT id,'R1',ordered_on,'误发','test' FROM tr_orders WHERE order_no='O10'")
        board=self.get("/orders",board="1")
        self.assertEqual(board["pending"]["total"],1)
        self.assertEqual(board["shipped"]["total"],9)
        self.assertEqual(len(board["shipped"]["rows"]),8)
        detail=self.get("/orders",status="已发货",active_only="1")["rows"]
        self.assertEqual([r["id"] for r in detail[:8]],[r["id"] for r in board["shipped"]["rows"]])
        self.assertEqual(len(detail),9)
        self.assertEqual(len(self.get("/orders")["rows"]),11)

    def test_order_pages_filter_before_limit_and_export_every_line(self):
        import jobs
        for i in range(63):
            self.post("/orders",dict(self.order,source_id=str(i),order_no=f"Ord-{i}"))
        first=self.get("/orders")
        second=self.get("/orders",offset=str(first["next_offset"]))
        self.assertEqual((len(first["rows"]),len(second["rows"]),second["next_offset"]),(50,13,None))
        ids=[r["id"] for r in first["rows"]+second["rows"]]
        self.assertEqual(ids,sorted(set(ids),reverse=True))
        matches=self.get("/orders",q="ord-1",limit=3)
        self.assertEqual([r["order_no"] for r in matches["rows"]],["Ord-19","Ord-18","Ord-17"])
        self.assertEqual(jobs.report_data(self.db,"orders","2026-11-01","2026-11-30")[1],63)
        with self.assertRaises(ValueError):
            self.get("/orders",limit=201)

    def test_maximum_allocation_uses_bounded_ledger_queries(self):
        allocations = []
        for i in range(1000):
            line = self.post("/orders", dict(self.order, source_id=str(i), order_no=str(i)))
            allocations.append({"order_id":line["id"], "amount":1})
        for entry in (allocations[0], allocations[-1]):
            self.post("/refunds", dict(source_id="R"+str(entry["order_id"]), order_id=entry["order_id"],
                                       occurred_on="2026-12-01", qty=1))
        trace = []
        self.db.set_trace_callback(trace.append)
        try:
            voucher = dict(ref="BULK", side="ar", paid_on="2026-12-02", allocations=allocations)
            self.assertEqual(self.post("/payments", voucher)["amount"], 1000)
        finally:
            self.db.set_trace_callback(None)
        reads = [q for q in trace if q.lstrip().upper().startswith(("SELECT", "WITH"))]
        self.assertLessEqual(len(reads), 5)
        self.assertTrue(self.post("/payments", voucher)["duplicate"])
        self.assertEqual(self.get("/settlements", side="ar")["rows"][0]["paid"], 1000)

    def test_pilot_cross_month_refund_payments_and_idempotency(self):
        result=self.post("/orders",self.order)
        self.assertTrue(self.post("/orders",self.order)["duplicate"])
        id=result["id"]
        refund=dict(source_id="TH1",order_id=id,occurred_on="2026-12-01",qty=2)
        self.post("/refunds",refund)
        self.assertTrue(self.post("/refunds",refund)["duplicate"])
        with self.assertRaises(ValueError):
            self.post("/refunds",dict(refund,qty=1))
        ar=dict(ref="SK1",order_id=id,paid_on="2026-12-02",amount=30000,side="ar")
        self.post("/payments",ar)
        self.assertTrue(self.post("/payments",ar)["duplicate"])
        self.post("/payments",dict(ar,ref="FK1",amount=20000,side="ap"))
        line=self.get("/orders")["rows"][0]
        self.assertEqual((line["net_sales_cents"],line["ar_cents"],line["ap_cents"]), (79200,56000,40000))
        overview=self.get("/overview")
        self.assertEqual((overview["receivable"],overview["payable"]),(26000,20000))
        self.assertEqual(self.get("/refunds")["rows"][0]["occurred_on"],"2026-12-01")
        with self.assertRaises(ValueError):
            self.post("/payments",dict(ar,amount=30001))

    def test_recover_invalid_order_and_same_source_conflict(self):
        with self.assertRaises(ValueError):
            self.post("/orders",dict(self.order,qty=-1))
        self.post("/orders",self.order)
        for data in (dict(self.order,source_id="other"), dict(self.order,qty=2)):
            with self.assertRaises(ValueError):
                self.post("/orders",data)
        self.assertEqual(len(self.get("/orders")["rows"]),1)
        self.assertEqual(self.get("/orders",start="2026-12-01")["rows"],[])

    def test_group_sku_dedup_unknown_retail(self):
        self.post("/orders",self.order)
        self.post("/items",dict(self.item,group_code="G1",sku="B"))
        unknown=dict(self.order,sku="B",source_id="web-2",line_no="2")
        del unknown["retail_cents"]
        self.post("/orders",unknown)
        summary=self.get("/groups")["rows"][0]
        self.assertEqual(summary["orders"],1)
        self.assertEqual([item["orders"] for item in summary["items"]],[1,1])
        self.assertEqual(summary["missing_retail"],1)
        self.assertEqual(summary["sales"],99000)
        self.assertEqual(self.get("/overview")["missing_retail"],1)

    def test_separate_stock_owners_and_self_fulfillment(self):
        self.post("/groups",dict(self.group,code="G2",brand="品牌乙",items=[dict(self.item,kind="自有",warehouse="自有仓")],
                                 ar_node="已签收",ap_node="已确认"))
        s=dict(sku="A",warehouse="自有仓",owner="本公司",quantity=12,ref="STK1",occurred_on="2026-11-27")
        self.post("/stock",s)
        self.assertTrue(self.post("/stock",s)["duplicate"])
        pending=dict(self.order,group_code="G2",status="待发货")
        result=self.post("/orders",pending)
        line_id=result["id"]
        own=lambda:next(r for r in self.get("/stock")["rows"] if r["kind"]=="自有")
        self.assertEqual((own()["reserved"],own()["available"]),(10,2))
        with self.assertRaises(ValueError):
            self.post("/stock",dict(s,ref="STK2",quantity=5))
        with self.assertRaises(ValueError):
            self.post("/orders",dict(pending,source_id="s2",order_no="o2",qty=3))
        for status,available,ar,ap in [('已发货',2,0,0),('已签收',2,70000,0),('已确认',2,70000,50000)]:
            self.post("/status",dict(order_id=line_id,status=status,occurred_on="2026-11-28"))
            self.assertEqual((own()["available"],own()["reserved"]),(available,0))
            line=self.get("/orders")["rows"][0]
            self.assertEqual((line["ar_cents"],line["ap_cents"]),(ar,ap))
        self.assertTrue(self.post("/orders",pending)["duplicate"])
        self.post("/refunds",dict(source_id="RT1",order_id=line_id,occurred_on="2026-11-29",qty=2,restock=1))
        self.assertEqual(own()["available"],3)
        self.post("/orders",dict(self.order,source_id="supplier-line"))
        self.assertEqual(own()["available"],3)
        self.assertIsNone(next(r for r in self.get("/stock")["rows"] if r["kind"]=="代发")["available"])

    def test_cancellation_and_excess_refund(self):
        result=self.post("/orders",dict(self.order,status="待发货"))
        self.post("/status",dict(order_id=result["id"],status="已取消"))
        self.assertEqual(self.get("/overview")["order_count"],0)
        self.assertEqual(self.get("/groups")["rows"][0]["sales"],0)
        with self.assertRaises(ValueError):
            self.post("/status",dict(order_id=result["id"],status="已发货"))
        id=self.post("/orders",dict(self.order,order_no="new",source_id="new"))["id"]
        self.post("/refunds",dict(source_id="R1",order_id=id,occurred_on="2026-12-01",qty=9))
        with self.assertRaises(ValueError):
            self.post("/refunds",dict(source_id="R2",order_id=id,occurred_on="2026-12-01",qty=2))
        self.assertEqual(len(self.get("/refunds")["rows"]),1)

    def test_multi_order_allocation_atomic(self):
        id1=self.post("/orders",self.order)["id"]
        id2=self.post("/orders",dict(self.order,source_id="another",order_no="T2"))["id"]
        allocations=[{"order_id":id1,"amount":15000},{"order_id":id2,"amount":12000}]
        voucher=dict(ref="BANK01",side="ar",paid_on="2026-12-02",allocations=allocations)
        self.assertEqual(self.post("/payments",voucher)["amount"],27000)
        self.assertEqual(self.get("/settlements",side="ar")["rows"][0]["paid"],27000)
        with self.assertRaises(ValueError):
            self.post("/payments",dict(voucher,ref="B02",allocations=[allocations[0],{"order_id":id2,"amount":70001}]))
        self.assertEqual(self.get("/settlements",side="ar")["rows"][0]["paid"],27000)

    def test_refund_after_full_payment_then_reimburse_customer(self):
        line=self.post("/orders",self.order)["id"]
        base=dict(side="ar",order_id=line,paid_on="2026-12-02")
        self.post("/payments",dict(base,ref="A",amount=70000))
        self.post("/refunds",dict(source_id="R",order_id=line,occurred_on="2026-12-02",qty=2))
        self.assertEqual(self.get("/overview")["receivable"],-14000)
        self.post("/payments",dict(base,ref="B",amount=14000,direction="reverse"))
        self.assertEqual(self.get("/overview")["receivable"],0)
        with self.assertRaises(ValueError):
            self.post("/payments",dict(base,ref="C",amount=1,direction="reverse"))

    def test_complete_missing_retail_matches_each_prior_refund(self):
        order=dict(self.order,retail_cents=None)
        line=self.post("/orders",order)["id"]
        refund=self.post("/refunds",dict(source_id="R",order_id=line,occurred_on="2026-12-01",qty=2))
        body=dict(order_id=line,retail_cents=10000)
        with self.assertRaises(ValueError):
            self.post("/retail-price",body)
        self.post("/retail-price",dict(body,refund_amounts={str(refund["id"]):19500}))
        self.assertEqual(self.get("/overview")["net_sales"],80500)
        self.assertTrue(self.post("/orders",order)["duplicate"])

    def test_status_cannot_predate_unrecognized_shipment_or_duplicate_stock(self):
        self.post("/groups",dict(self.group,code="G2",ar_node="已签收",ap_node="已签收",
                                 items=[dict(self.item,kind="自有",warehouse="自有仓")]))
        self.post("/stock",dict(sku="A",warehouse="自有仓",owner="本公司",quantity=12,
                                ref="S",occurred_on="2026-11-27"))
        data=dict(self.order,group_code="G2",status="已发货",status_on="2026-12-02")
        key=self.post("/orders",data)["id"]
        self.assertTrue(self.post("/orders",data)["duplicate"])
        for legacy in (False,True):
            if legacy:
                with self.db:
                    self.db.execute("UPDATE tr_orders SET status_on=NULL WHERE id=?",(key,))
                trade.init(self.db)
            with self.assertRaisesRegex(ValueError,"生效日"):
                self.post("/status",dict(order_id=key,status="已签收",occurred_on="2026-11-29"))
            self.assertIsNone(self.db.execute("SELECT 1 FROM tr_recognition WHERE order_id=?",(key,)).fetchone())
            with self.assertRaises(ValueError):
                self.post("/payments",dict(side="ar",order_id=key,paid_on="2026-11-30",ref="R",amount=70000))
        self.post("/status",dict(order_id=key,status="已签收",occurred_on="2026-12-02"))
        self.assertEqual(dict(self.db.execute("SELECT side,occurred_on FROM tr_recognition")),
                         {"ar":"2026-12-02","ap":"2026-12-02"})
        self.assertEqual(self.db.execute("SELECT on_hand FROM tr_stock WHERE kind='自有'").fetchone()[0],2)

    def test_platform_replay_keeps_dates_before_both_settlement_nodes(self):
        self.post("/groups",dict(self.group,code="G2",ar_node="已确认",ap_node="已确认"))
        data=dict(self.order,group_code="G2",status="待发货")
        key=self.post("/orders",data)["id"]
        shipped=dict(data,status="已发货",status_on="2026-12-02")
        self.assertTrue(self.post("/orders",shipped)["updated"])
        self.assertTrue(self.post("/orders",dict(shipped,status_on="2026-11-28"))["duplicate"])
        with self.assertRaisesRegex(ValueError,"生效日"):
            self.post("/orders",dict(data,status="已签收",status_on="2026-11-29"))
        self.post("/orders",dict(data,status="已签收",status_on="2026-12-03"))
        with self.assertRaisesRegex(ValueError,"生效日"):
            self.post("/status",dict(order_id=key,status="已确认",occurred_on="2026-12-02"))
        self.assertIsNone(self.db.execute("SELECT 1 FROM tr_recognition").fetchone())
        self.assertEqual(self.db.execute("SELECT status_on FROM tr_orders").fetchone()[0],"2026-12-03")

    def test_month_cutoff_receivable_recorded_on_actual_recognition_date(self):
        self.post("/groups",dict(self.group,code="G2",ar_node="已签收"))
        line=self.post("/orders",dict(self.order,group_code="G2"))["id"]
        self.post("/status",dict(order_id=line,status="已签收",occurred_on="2026-12-01"))
        events=dict(self.db.execute("SELECT side,occurred_on FROM tr_recognition WHERE order_id=?",(line,)))
        self.assertEqual(events,{"ap":"2026-11-28","ar":"2026-12-01"})
        with self.assertRaises(ValueError):
            self.post("/payments",dict(side="ar",order_id=line,paid_on="2026-11-29",ref="A",amount=5000))

    def test_exact_line_amounts_and_three_returns_settle_to_original_cent(self):
        order=dict(self.order,qty=3,retail_total_cents=10000,supply_total_cents=10001,cost_total_cents=7100)
        order.pop("retail_cents")
        line=self.post("/orders",order)["id"]
        self.assertTrue(self.post("/orders",order)["duplicate"])
        with self.assertRaises(ValueError):
            self.post("/orders",dict(order,supply_total_cents=10000))
        entry=self.get("/orders")["rows"][0]
        self.assertIsNone(entry["retail_cents"])
        self.assertEqual(entry["retail_total_cents"],10000)
        self.assertEqual(self.get("/overview")["missing_retail"],0)
        self.assertEqual(self.get("/groups")["rows"][0]["missing_retail"],0)
        self.assertEqual(self.get("/overview")["receivable"],10001)
        refunds=[]
        for i in range(3):
            body=dict(source_id="RET"+str(i),order_id=line,occurred_on="2026-12-01",qty=1)
            self.post("/refunds",body)
            refunds.append(body)
        values=self.db.execute("SELECT retail_amount,ar_amount,ap_amount FROM tr_refunds ORDER BY id").fetchall()
        self.assertEqual([tuple(r) for r in values],[(3333,3334,2367),(3334,3333,2366),(3333,3334,2367)])
        self.assertTrue(self.post("/refunds",refunds[0])["duplicate"])
        self.assertTrue(self.post("/orders",order)["duplicate"])
        metrics=self.get("/overview")
        self.assertEqual((metrics["net_sales"],metrics["receivable"],metrics["payable"]),(0,0,0))

    def test_explicit_refund_amount_and_cumulative_remainder(self):
        order=dict(self.order,qty=3,retail_total_cents=10000)
        line=self.post("/orders",order)["id"]
        first=dict(source_id="R1",order_id=line,occurred_on="2026-12-01",qty=1,retail_amount=4200)
        self.post("/refunds",first)
        self.post("/refunds",dict(first,source_id="R2",qty=1,retail_amount=2200))
        self.post("/refunds",dict(source_id="R3",order_id=line,occurred_on="2026-12-01",qty=1))
        history=self.db.execute("SELECT retail_amount FROM tr_refunds ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in history],[4200,2200,3600])
        self.assertEqual(self.get("/overview")["net_sales"],0)
        self.assertTrue(self.post("/refunds",first)["duplicate"])

    def test_migrate_legacy_database_with_rows_and_old_view(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.executescript("""
            CREATE TABLE tr_orders(id INTEGER PRIMARY KEY,source_id TEXT,order_no TEXT,line_no TEXT,
                group_code TEXT,sku TEXT,warehouse TEXT,owner TEXT,ordered_on TEXT,qty INTEGER,
                retail_cents INTEGER,supply_cents INTEGER,cost_cents INTEGER,status TEXT,rank INTEGER,initial_rank INTEGER);
            CREATE VIEW tr_lines AS SELECT * FROM tr_orders;
            INSERT INTO tr_orders VALUES(1,'legacy','T','1','G1','A','品牌仓','品牌甲','2026-11-28',3,9900,7000,5000,'已发货',1,1);
        """)
        trade.init(db)
        trade.create_group(db,self.group)
        trade.init(db)
        row=trade.list_orders(db,{})[0]
        self.assertEqual((row["retail_total_cents"],row["supply_total_cents"],row["cost_total_cents"]),(29700,21000,15000))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM tr_orders").fetchone()[0],1)

if __name__=="__main__":
    unittest.main()
