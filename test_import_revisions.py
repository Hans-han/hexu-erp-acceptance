"""Regression coverage for machine and manual correction batches and worker boundaries."""
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import ads
import integration_api
import jobs
import trade


class ImportRevisionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "test.sqlite"
        self.db = db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        for module in (trade,ads,jobs):
            module.init(db)
        ads.account(db,dict(account_id="A",client="甲",wallet_id="W",start_date="2026-01-01"))
        db.commit()

    def test_explicit_correction_records_before_after_and_actor(self):
        first = "account_id,date,spend,eligible\nA,2026-05-01,12345,12000\n"
        jobs.import_rows(self.db,"spend",first)
        jobs.import_rows(self.db,"spend",first.replace("12345","13345"))
        self.assertTrue(jobs.import_rows(self.db,"spend",first)["duplicate"])
        data = dict(kind="spend",text=first,revision_id="Revision1",revision_reason="财务复核",_actor="张三")
        result = jobs.api(self.db,"POST","/import",data,{})
        self.assertEqual(result["summary"]["updated"],1)
        self.assertTrue(jobs.api(self.db,"POST","/import",data,{})["duplicate"])
        batch = jobs.state(self.db)["imports"][0]
        self.assertEqual((batch["actor"],batch["reason"]),("张三","财务复核"))
        changes = jobs.api(self.db,"GET","/import-changes",{},dict(id=str(result["id"])))["rows"]
        self.assertEqual([(x["old_spend"],x["spend"]) for x in changes],[(13345,12345)])
        for extra in ({"revision_reason":""},{"text":first.replace("12345","13345")},
                      {"revision_id":"Revision2","text":first.replace("05-01","05-02")}):
            with self.assertRaises(ValueError):
                jobs.api(self.db,"POST","/import",{**data,**extra},{})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM job_imports").fetchone()[0],3)

    @patch.dict(os.environ,ERP_IMPORT_KINDS="spend")
    def test_machine_legacy_retry_fingerprint_and_direct_rows(self):
        jobs.import_rows(self.db,"spend","account_id,date,spend,eligible\nA,2026-05-01,12345,12000\n")
        data = dict(kind="spend",rows=[dict(account_id="A",date="2026-05-01",spend=12345,eligible=12000)])
        with patch.object(jobs,"normalized_rows",side_effect=AssertionError):
            self.assertTrue(integration_api.ingest(self.db,data)["duplicate"])
            data["rows"][0]["spend"]=13345
            self.assertEqual(integration_api.ingest(self.db,data)["summary"]["updated"],1)
            data["rows"][0]["spend"]=-123
            with self.assertRaises(ValueError):
                integration_api.ingest(self.db,data)

    def test_wallet_conflict_rolls_back_and_stale_is_reported(self):
        header = "wallet_id,date,balance,observed_at\n"
        def row(hour,amount):
            return f"W,2026-05-01,{amount},2026-05-01T{hour:02d}:00:00+08:00\n"
        summary=jobs.import_rows(self.db,"wallets",header+row(9,100)+row(8,200)+row(9,100)+row(10,50))["summary"]
        self.assertEqual(summary,dict(inserted=1,stale=1,duplicate=1,updated=1,conflict=0,failed=0))
        with self.assertRaisesRegex(ValueError,"冲突"):
            jobs.import_rows(self.db,"wallets",header+row(11,400)+row(11,500))
        self.assertEqual(self.db.execute("SELECT balance FROM ad_wallets").fetchone()[0],50)

    def test_worker_files_and_rendering_do_not_block_other_writers(self):
        source = self.folder / "spend"
        source.mkdir()
        for n in (1,2):
            (source/f"{n}.csv").write_text(f"account_id,date,spend,eligible\nA,2026-05-0{n},100,100\n")
        writer = sqlite3.connect(self.path,timeout=0)
        self.addCleanup(writer.close)
        original_read = Path.read_text
        def check_file(path, **kwargs):
            writer.execute("BEGIN IMMEDIATE")
            writer.rollback()
            return original_read(path,**kwargs)
        with patch.object(Path,"read_text",check_file):
            jobs.scan_feed(self.db,self.folder,split=True)
        self.assertEqual(writer.execute("SELECT count(*) FROM job_imports").fetchone()[0],2)
        self.db.execute("UPDATE job_schedules SET next_day='2026-05-03', enabled=(kind='ads')")
        self.db.commit()
        render=jobs.report_data
        checked=[]
        def check_render(*args,**kwargs):
            writer.execute("BEGIN IMMEDIATE")
            writer.rollback()
            checked.append(True)
            return render(*args,**kwargs)
        moment=datetime(2026,5,3,12,tzinfo=jobs.CST)
        with self.db, patch.object(jobs,"report_data",side_effect=check_render):
            self.assertEqual(len(jobs.execute_due(self.db,moment,split=True)),1)
        self.assertTrue(checked)
        self.assertEqual(writer.execute("SELECT state FROM job_reports").fetchone()[0],"完成")

    def test_worker_preserves_changes_committed_while_rendering_revision(self):
        moment=datetime(2026,5,3,12,tzinfo=jobs.CST)
        with self.db:
            self.db.execute("UPDATE job_schedules SET next_day='2026-05-03',enabled=(kind='ads')")
            ads.spend_row(self.db,dict(account_id="A",date="2026-05-02",spend=100,eligible=100))
            jobs.execute_due(self.db,moment,split=True)
        with self.db:
            ads.spend_row(self.db,dict(account_id="A",date="2026-05-02",spend=200,eligible=200))
        writer=sqlite3.connect(self.path,timeout=0)
        self.addCleanup(writer.close)
        render=jobs.report_data
        def concurrent_edit(*args,**kwargs):
            result=render(*args,**kwargs)
            with writer:
                writer.execute("UPDATE ad_spend SET spend=300,eligible=300")
            return result
        with self.db, patch.object(jobs,"report_data",side_effect=concurrent_edit):
            self.assertEqual(jobs.execute_due(self.db,moment,split=True),[])
        self.assertEqual(writer.execute("SELECT count(*) FROM job_report_dirty").fetchone()[0],1)
        with self.db:
            self.assertEqual(len(jobs.execute_due(self.db,moment,split=True)),1)
        self.assertEqual(writer.execute("SELECT count(*) FROM job_report_dirty").fetchone()[0],0)
