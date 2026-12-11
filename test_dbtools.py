"""Exercise verified snapshots and recovery of an initialized ERP database."""
import contextlib
import io
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

import dbtools
import server


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.live = self.path / "live.sqlite3"
        env = mock.patch.dict(os.environ, {"ERP_DB": str(self.live), "ERP_DEMO": "1"})
        env.start()
        self.addCleanup(env.stop)
        server.initialize()

    def test_online_snapshot_excludes_pending_changes_and_revokes_sessions_on_restore(self):
        with contextlib.closing(sqlite3.connect(self.live)) as db:
            db.execute("INSERT INTO erp_sessions VALUES('test-token',1,'test-csrf',1999999999)")
            db.commit()
            db.execute("INSERT INTO erp_settings VALUES('unfinished','1')")
            buf = io.BytesIO()
            dbtools.backup(self.live, buf)
        restored = self.path / "recovered.sqlite3"
        dbtools.restore(io.BytesIO(buf.getvalue()), restored)
        with contextlib.closing(sqlite3.connect(restored)) as recovered:
            self.assertEqual(recovered.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(recovered.execute("SELECT count(*) FROM erp_sessions").fetchone()[0], 0)
            self.assertIsNone(recovered.execute("SELECT value FROM erp_settings WHERE key='unfinished'").fetchone())
            self.assertEqual(recovered.execute("SELECT value FROM erp_settings WHERE key='demo_seeded'").fetchone()[0], "1")
        with self.assertRaises(ValueError):
            dbtools.restore(io.BytesIO(buf.getvalue()), restored)

    def assert_schema_rejected(self, pattern):
        output = io.BytesIO()
        with self.assertRaisesRegex(ValueError, pattern):
            dbtools.backup(self.live, output)
        self.assertEqual(output.getvalue(), b"")
        target = self.path / "incomplete.sqlite3"
        with self.live.open("rb") as raw, self.assertRaisesRegex(ValueError, pattern):
            dbtools.restore(raw, target)
        self.assertFalse(target.exists())

    def test_missing_business_table_rejected_before_publication(self):
        with contextlib.closing(sqlite3.connect(self.live)) as db, db:
            db.execute("DROP TABLE job_imports")
        self.assert_schema_rejected("job_imports")

    def test_missing_business_column_rejected_before_publication(self):
        with contextlib.closing(sqlite3.connect(self.live)) as db, db:
            db.execute("ALTER TABLE tr_stock_moves RENAME COLUMN ending TO incomplete")
        self.assert_schema_rejected("tr_stock_moves.*ending")

    def test_existing_deposit_views_require_the_adjustment_ledger(self):
        with contextlib.closing(sqlite3.connect(self.live)) as db, db:
            db.execute("DROP TABLE deposit_adjustments")
        self.assert_schema_rejected("deposit_adjustments")

    def test_invalid_business_foreign_key_rejected(self):
        with contextlib.closing(sqlite3.connect(self.live)) as db, db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("INSERT INTO tr_payments(voucher,order_id,amount) VALUES(?,?,?)", ("unknown",-1,1))
        self.assert_schema_rejected("外键")

    def test_backup_and_restore_before_product_revision_tables(self):
        with contextlib.closing(sqlite3.connect(self.live)) as db, db:
            db.execute("DROP TABLE product_edits")
            original = db.execute("SELECT COUNT(*),SUM(qty) FROM tr_orders").fetchone()
        output = io.BytesIO()
        dbtools.backup(self.live, output)
        target = self.path / "legacy.sqlite3"
        output.seek(0)
        dbtools.restore(output, target)
        with contextlib.closing(sqlite3.connect(target)) as db:
            self.assertEqual(original, db.execute("SELECT COUNT(*),SUM(qty) FROM tr_orders").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='product_edits'").fetchone())

    def test_corrupt_input_does_not_publish_output(self):
        output = self.path / "broken.sqlite3"
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            dbtools.restore(io.BytesIO(b"broken snapshot"), output)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
