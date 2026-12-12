"""Exercise a second writer committing during an active order export."""
import csv
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

import trade


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "orders.sqlite3"
        self.reader, self.writer = sqlite3.connect(path), sqlite3.connect(path)
        for db in (self.reader, self.writer):
            self.addCleanup(db.close)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
        self.writer.execute("PRAGMA journal_mode=WAL")
        trade.init(self.writer)
        with self.writer:
            for i in (1, 2):
                trade.create_group(self.writer, dict(code=f"G{i}", name="试点", client=f"客户{i}", brand=f"品牌{i}",
                    starts_on="2026-11-01", ends_on="2026-11-30", mechanism="包邮",
                    items=[dict(sku="A", name="茶", warehouse="品牌仓", kind="代发",
                                retail_cents=9900, supply_cents=7000, cost_cents=5000)]))
            for i in range(201):
                self.add(i)
            self.add(500, group="G2")

    def add(self, i, group="G1", number=None):
        return trade.enter_order(self.writer, dict(source_id=str(i), order_no=number or f"ORD-{i}",
            group_code=group, sku="A", ordered_on="2026-11-28", qty=1, retail_cents=9900))

    def snapshot(self, mode, **filters):
        return trade.api(self.reader, "GET", "/orders", {}, dict(snapshot=mode, **filters))

    def during_read(self, operation):
        def factory(cursor, values):
            row = sqlite3.Row(cursor, values)
            if "source_id" in row.keys() and row["source_id"] == "1":
                self.reader.row_factory = sqlite3.Row
                with self.writer:
                    operation()
            return row
        self.reader.row_factory = factory

    def test_csv_is_one_filtered_snapshot_across_concurrent_insert(self):
        self.during_read(lambda: self.add(201))
        result = self.snapshot("csv", group_code="G1", q="ord-")
        rows = list(csv.reader(io.StringIO(result["csv"])))
        self.assertEqual(result["count"], 201)
        self.assertEqual(len(rows[0]), 26)
        self.assertEqual([row[0] for row in rows[1:]], [str(i) for i in reversed(range(201))])
        self.assertEqual(rows[1][18:21], ["99.00", "70.00", "50.00"])
        self.assertEqual(self.snapshot("csv", group_code="G1")["count"], 202)
        self.assertEqual(self.snapshot("csv", q="ORD-500", group_code="G1")["count"], 0)
        with self.writer:
            self.add(202, number='=1+1,"A"')
        safe = self.snapshot("csv", order_no='=1+1,"A"')
        self.assertEqual(list(csv.reader(io.StringIO(safe["csv"])))[1][1], "'" + '=1+1,"A"')

    def test_party_summary_and_rows_are_from_the_same_snapshot(self):
        self.during_read(lambda: trade.enter_payment(self.writer, dict(ref="pay", side="ar",
                         paid_on="2026-11-28", order_id=1, amount=100)))
        result = self.snapshot("ar", client="客户1")
        self.assertEqual(len(result["rows"]), 201)
        self.assertEqual(result["balance"], 201*7000)
        self.assertEqual(sum(r["received_cents"] for r in result["rows"]), result["paid"])
        self.assertEqual(self.snapshot("ar", client="客户1")["balance"], 201*7000 - 100)
        self.assertEqual(self.snapshot("ap", brand="品牌2")["balance"], 5000)

    def test_invalid_modes_and_paging_rejected(self):
        for mode, query in [("ar", {}), ("ap", {"client": "客户1"}), ("csv", {"offset": 0}),
                            ("csv", {"limit": 30}), ("other", {})]:
            with self.assertRaises(ValueError):
                self.snapshot(mode, **query)
