"""No network. Model aliyun oss cp transfers with in-memory objects."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import oss_archive as archive
import server


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.live = self.base / 'live.sqlite3'
        self.dest = self.base / 'restored.sqlite3'
        self.local = self.base / 'backup'
        self.oss = 'oss://example-training/erp'
        with patch.dict(os.environ, ERP_DB=str(self.live), ERP_DEMO='1'):
            server.initialize()
        with closing(sqlite3.connect(self.live)) as db, db:
            db.execute("INSERT INTO product_library VALUES ('ZZ-ZZ','样品','品牌','2025')")
            for _ in range(2):
                self.product = db.execute("""INSERT INTO product_sources(sku,kind,title,blob,created)
                    VALUES('ZZ-ZZ','image','图',?,'2025')""",(b'image',)).lastrowid
            self.report = db.execute("""INSERT INTO job_reports(kind,start_day,end_day,state,stamp,payload)
                VALUES('orders','2025-01-01','2025-01-01','完成','2025',?)""",(b'report',)).lastrowid
            db.execute("INSERT INTO erp_sessions VALUES('abc',1,'csrf',9999999999)")
        self.objects = {}
        def command(cmd, **opts):
            self.assertEqual(cmd[:3], ['aliyun','oss','cp'])
            self.assertEqual(cmd[5:], ['-f'])
            src,dst = cmd[3:5]
            if src.startswith('oss://'):
                Path(dst).write_bytes(self.objects[src])
            else:
                self.objects[dst] = Path(src).read_bytes()
        self.cli = patch('oss_archive.subprocess.run',side_effect=command)
        self.run_cli = self.cli.start()
        self.addCleanup(self.cli.stop)
        self.receipt = archive.prepare(self.live,self.local)
        self.run_cli.assert_not_called()

    def test_round_trip(self):
        count = archive.upload(self.local,self.oss,self.receipt)
        self.assertEqual(count,len(self.objects))
        self.assertTrue(list(self.objects)[-1].endswith('/manifest.json'))
        self.assertEqual(list(self.objects.values()).count(b'image'),1)
        archive.restore(self.oss,self.receipt,self.dest)
        with closing(sqlite3.connect(self.dest)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM erp_sessions').fetchone()[0],0)
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0],'wal')
            self.assertEqual(db.execute('SELECT payload FROM job_reports WHERE id=?',(self.report,)).fetchone()[0],b'report')
        for kind, key in [('product',self.product),('report',self.report)]:
            out = self.base / kind
            archive.restore(self.oss,self.receipt,out,kind,key)
            self.assertEqual(out.read_bytes(), b'image' if kind=='product' else b'report')
            self.assertEqual(out.stat().st_mode & 0o777,0o600)
            with self.assertRaises(ValueError):
                archive.restore(self.oss,self.receipt,out,kind,key)
        with self.assertRaises(ValueError):
            archive.restore(self.oss,self.receipt,self.live)

    def test_corruption_fails_closed(self):
        archive.upload(self.local,self.oss,self.receipt)
        root=archive.oss_root(self.oss,self.receipt)
        for name in ('erp.sqlite3','manifest.json'):
            original=self.objects[root+name]
            self.objects[root+name]=b'x'
            with self.assertRaisesRegex(ValueError,'SHA-256'):
                archive.restore(self.oss,self.receipt,self.dest)
            self.assertFalse(self.dest.exists())
            self.objects[root+name]=original
        self.objects[next(k for k,v in self.objects.items() if v==b'image')]=b'x'
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            archive.restore(self.oss,self.receipt,self.dest,'product',self.product)
        self.assertFalse(self.dest.exists())

    def test_cli_failure_leaves_local_backup(self):
        self.run_cli.side_effect = subprocess.CalledProcessError(1,['aliyun'])
        with self.assertRaisesRegex(ValueError,'OSS'):
            archive.upload(self.local,self.oss,self.receipt)
        archive.restore(str(self.local),self.receipt,self.dest)
        self.assertTrue(self.dest.is_file())
        with self.assertRaises(FileExistsError):
            archive.prepare(self.live,self.local)

    def test_invalid_target_or_local_snapshot_never_sent(self):
        with self.assertRaises(ValueError):
            archive.upload(self.local,'oss://bucket/../wrong',self.receipt)
        (self.local/'erp.sqlite3').write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            archive.upload(self.local,self.oss,self.receipt)
        self.run_cli.assert_not_called()
