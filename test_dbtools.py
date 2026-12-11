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

    def test_corrupt_input_does_not_publish_output(self):
        output = self.path / "broken.sqlite3"
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            dbtools.restore(io.BytesIO(b"broken snapshot"), output)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
