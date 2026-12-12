"""Regression tests for selective Workbench reads and pagination."""
import json
import sqlite3
import unittest

import fulfillment
import trade
import workbench_mcp


class WorkbenchReads(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        trade.init(self.db)
        for group, brand, kind in (("A","Brand","代发"),("B","Other","自有")):
            trade.create_group(self.db, dict(code=group, name=group, client="Client", brand=brand,
                starts_on="2026-10-01", ends_on="2026-11-30",
                items=[dict(sku="S", name=group, warehouse="W", kind=kind,
                            supply_cents=200, cost_cents=100, retail_cents=300)]))

    def read(self, name, args):
        return workbench_mcp.execute(self.db, {"role":"viewer","name":"agent-distribution"}, name, args)

    def test_stock_matches_full_inventory_for_all_owners(self):
        trade.sync_stock(self.db, dict(ref="count", sku="S", warehouse="W", owner="本公司",
                                       quantity=3, occurred_on="2026-11-01"))
        trade.enter_order(self.db, dict(source_id="p", order_no="p", group_code="B", sku="S",
                                        qty=1, status="待发货", ordered_on="2026-11-02"))
        self.db.execute("INSERT INTO tr_stock(sku,warehouse,owner,kind,on_hand,updated_on) VALUES('X','W','Brand','代发',NULL,NULL)")
        rows = self.read("get_stock", {"sku":"S"})["rows"]
        self.assertEqual(rows, [r for r in trade.stocks(self.db) if r["sku"]=="S"])
        self.assertEqual([r["available"] for r in rows], [None, 2])
        self.assertEqual(self.read("get_stock", {"sku":"absent"})["rows"], [])

    def test_page_boundaries_and_candidate_scope(self):
        def insert(i):
            row = dict(order_no=str(i), line_no="1", sku="S", qty=1, warehouse="W",
                       ordered_on="2026-12-01" if i==4 else "2026-11-01")
            self.db.execute("""INSERT INTO tr_claims(source_id,tenant,shop,source_order,line_no,payload,
                allowed_groups,modified) VALUES(?,'T','Shop',?,'1',?,?,'same')""",
                (f"C{i:03}", str(i), json.dumps(row), json.dumps(["B"] if i%2 else ["B","A"])))
        for i in reversed(range(50)):
            insert(i)
        self.assertIsNone(self.read("list_pending_claims", {})["next_offset"])
        insert(50)
        queries = []
        self.db.set_trace_callback(queries.append)
        try:
            page = self.read("list_pending_claims", {})
        finally:
            self.db.set_trace_callback(None)
        self.assertEqual(len(queries), 2)
        self.assertEqual(page["next_offset"], 50)
        self.assertEqual([r["source_id"] for r in page["rows"]], [f"C{i:03}" for i in range(50)])
        self.assertEqual([page["rows"][i]["candidates"] for i in (0,1,4)], [["A","B"],["B"],[]])
        last = self.read("list_pending_claims", {"offset":50})
        self.assertIsNone(last["next_offset"])
        self.assertEqual(last["rows"][0]["source_id"], "C050")
        self.assertEqual(self.read("list_pending_claims", {"offset":51}), {"rows":[], "next_offset":None})
        self.db.execute("UPDATE tr_claims SET assigned_group='A' WHERE source_id='C000'")
        self.assertEqual(self.read("list_pending_claims", {})["rows"][0]["source_id"], "C001")
        self.assertEqual([r["source_id"] for r in fulfillment.pending(self.db, True)], ["C000"])
