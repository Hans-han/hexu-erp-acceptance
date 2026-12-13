from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import tempfile
import threading
import sqlite3
import unittest

import ads
from qianchuan_import import apply_daily, list_daily, mapped_ids, validate_mapping


DAY = "2026-12-01"


def row(key="101", amount=125, day=DAY):
    return dict(advertiser_id=key, day=day, cost_cents=amount)


class QianchuanImportTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        ads.init(self.db)
        for key, product in [("101", "巨量千川"), ("102", "巨量千川"), ("103", "巨量广告"), ("demo", "巨量千川")]:
            ads.account(self.db, dict(account_id=key, product=product, client="客户甲",
                                      wallet_id="W", start_date=DAY))

    def test_only_active_mapped_accounts(self):
        self.assertEqual(mapped_ids(self.db, DAY), ["101", "102"])
        self.assertEqual(mapped_ids(self.db, "2026-11-30"), [])
        self.assertEqual(validate_mapping(self.db, "101", DAY), "客户甲")
        for invalid in [row("103"), row("104"), row(day="2026-11-30"), row(day="20261201"),
                        row("demo"), row(101), row("0101"), row(str(2**63)), row(amount=True),
                        row(amount=-1), row(amount=1.2), {}, None]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                apply_daily(self.db, [row(), invalid])
            self.assertEqual(list_daily(self.db, DAY), [])
        with self.assertRaises(ValueError):
            apply_daily(self.db, [])

    def test_stage_idempotent_and_missing_is_not_zero(self):
        batch = [row(), row(), row("102", 0), row(day="2026-12-02")]
        self.assertEqual(apply_daily(self.db, batch),
                         dict(ok=True, inserted=3, duplicates=1, cost_cents=250, accounts=2))
        self.assertEqual(apply_daily(self.db, batch)["duplicates"], 4)
        records = list_daily(self.db, DAY)
        self.assertEqual([r["cost_cents"] for r in records], [125, 0])
        self.assertIsNone(records[1]["ledger_cents"])
        self.assertIsNone(records[1]["difference_cents"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM ad_spend").fetchone()[0], 0)

    def test_conflict_rollback_and_caller_owns_transaction(self):
        apply_daily(self.db, [row()])
        self.db.execute("BEGIN IMMEDIATE")
        with self.assertRaisesRegex(ValueError, "冲突"):
            apply_daily(self.db, [row("102"), row(amount=126)])
        self.assertEqual(len(list_daily(self.db, DAY)), 1)
        apply_daily(self.db, [row("102")])
        self.db.rollback()
        self.assertEqual(len(list_daily(self.db, DAY)), 1)

    def test_reconciliation_never_overwrites_ledger_or_confirmed_rebate(self):
        ads.spend_row(self.db, dict(account_id="101", date=DAY, spend=150, eligible=100))
        self.db.execute("""INSERT INTO ad_policies VALUES
            ('P','客户甲','巨量千川','测试','2026-12-01','2026-12-31','flat','[]')""")
        self.db.execute("INSERT INTO ad_confirmations VALUES ('P','2026-12',20)")
        apply_daily(self.db, [row()])
        self.assertEqual(list_daily(self.db, DAY)[0]["difference_cents"], -25)
        self.assertEqual(tuple(self.db.execute("SELECT spend,eligible FROM ad_spend").fetchone()), (150,100))
        self.assertEqual(self.db.execute("SELECT amount FROM ad_confirmations").fetchone()[0], 20)

    def test_two_simultaneous_imports_only_stage_once(self):
        with tempfile.TemporaryDirectory() as folder:
            path = folder + "/stage.db"
            with closing(sqlite3.connect(path)) as db:
                self.db.backup(db)
                db.execute("PRAGMA journal_mode=WAL")
            ready = threading.Barrier(2, timeout=5)

            def stage():
                with closing(sqlite3.connect(path)) as db:
                    ready.wait()
                    return apply_daily(db, [row()])["inserted"]

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(stage) for _ in range(2)]
                self.assertEqual(sorted(task.result() for task in results), [0, 1])
