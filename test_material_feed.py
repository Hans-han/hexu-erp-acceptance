"""Synthetic official files, daily material acquisition and exact rebate comparisons."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import ad_profit
import agent_read
import ads
import material_feed as mf
import material_queue as mq
import rebate_source
from test_rebate_source import A, ENV, HEADER, RAW, fill, zipped


BASE = dict(client="甲", account_id="111", product="巨量千川",
            ref_start="2026-01-01", ref_end="2026-01-01", start="2026-01-02", end="2026-01-02")
ZERO = (HEADER + "2026-01-03,111,333,0,否,N\r\n").encode()
POLICY = "测试政策第一版"


class MaterialFeedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.out = self.folder / "catalog.json"
        self.inbox = self.folder / "queue"
        self.inbox.mkdir()
        env = patch.dict(os.environ, ERP_MATERIAL_FILE=str(self.out), **ENV)
        env.start()
        self.addCleanup(env.stop)
        db = self.db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        ads.init(db)
        fill(db)
        db.commit()

    def ticket(self, name="2026-01-02--job1", **changes):
        values = dict(agent_id="100", reference=POLICY, confirmed=True, source="file")
        values.update(changes)
        path = self.inbox / (name + ".json")
        path.write_text(json.dumps(values), encoding="utf-8")
        return path

    def test_checked_file_to_profit_without_writing_ledger(self):
        ticket = self.ticket()
        ticket.with_suffix(".zip").write_bytes(zipped(RAW))
        count = self.db.total_changes
        with patch.object(rebate_source, "_download") as download:
            mq.run_batch(self.inbox)
            download.assert_not_called()
        rows, label = mf.resolve(self.db, BASE)
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["account_id"] for r in rows}, {"111"})
        self.assertNotIn("job1",label)
        result = ad_profit.preview(self.db, dict(BASE, material_rows=rows, customer_bps=100))
        self.assertEqual(result["material_summary"]["quality_cents"], 1001)
        self.assertEqual(result["material_summary"]["first_cents"], 1001)
        self.assertEqual(result["material_summary"]["overlap_cents"], 1001)
        self.assertEqual((result["material"],result["customer"],result["profit"]), (50,20,30))
        self.assertEqual(count, self.db.total_changes)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o640)
        self.assertNotIn("fake-credential", self.out.read_text())

    def test_daily_download_has_explicit_scope_and_is_idempotent(self):
        self.ticket(source="official")
        with patch.object(rebate_source, "_download", return_value=RAW) as download:
            mq.run_batch(self.inbox)
            download.assert_not_called()
            self.assertFalse(self.out.exists())
            mq.run_batch(self.inbox, download=True)
            # A worker interrupted after publication must not download a second time.
            (self.inbox / "2026-01-02--job1.done").unlink()
            mq.run_batch(self.inbox, download=True)
            self.ticket("2026-01-03--job1", source="official")
            self.assertEqual((0,1), mq.run_batch(self.inbox, download=True))
            download.assert_called_once_with("100", "job1")
        self.assertIsNotNone(mf.resolve(self.db,BASE)[0])

    def test_zero_days_require_positive_evidence_and_offsets_do_not_cancel(self):
        mf.publish(RAW,"day2",POLICY)
        both = dict(BASE,end="2026-01-03")
        self.assertIsNone(mf.resolve(self.db,both)[0])
        mf.publish(ZERO,"day3",POLICY)
        self.assertEqual(len(mf.resolve(self.db,both)[0]),3)
        self.db.execute("UPDATE ad_spend SET spend = 1000 WHERE account_id='111'")
        self.assertIsNone(mf.resolve(self.db,both)[0])
        self.db.execute("DELETE FROM ad_spend WHERE account_id='111' AND date='2026-01-03'")
        self.assertIsNone(mf.resolve(self.db,both)[0])

    def test_invalid_changes_do_not_replace_the_previous_snapshot(self):
        mf.publish(RAW,"job",POLICY)
        saved = self.out.read_bytes()
        mf.publish(RAW,"job",POLICY)
        self.assertEqual(saved,self.out.read_bytes())
        for raw, task, reference in [(ZERO,"job",POLICY),(ZERO,"new","不同版本"),
                                      (ZERO,"new","前测"),(ZERO,"../job",POLICY),
                                      ((HEADER+A).encode(),"partial",POLICY),
                                      (RAW.replace(b",Y",b",?"),"unknown",POLICY)]:
            with self.assertRaises(ValueError):
                mf.publish(raw,task,reference)
            self.assertEqual(saved,self.out.read_bytes())

    def test_index_keeps_validated_data_private_and_reloads_replacements(self):
        mf.publish(RAW,"job",POLICY)
        with patch.object(mf, "_load_snapshot", wraps=mf._load_snapshot) as read:
            rows, _ = mf.resolve(self.db, BASE)
            self.assertTrue(rows)
            rows[0]["cost_cents"] = -1
            self.assertNotEqual(mf.resolve(self.db, BASE)[0][0]["cost_cents"], -1)
            with patch.dict(os.environ, ERP_REBATE_AGENT_ID="101"):
                self.assertIsNone(mf.resolve(self.db, BASE)[0])
            self.assertEqual(read.call_count, 1)
            raw = self.out.read_bytes()
            tmp = self.out.with_suffix(".new")
            tmp.write_bytes(raw.replace(b"1001",b"1002"))
            tmp.replace(self.out)
            self.assertIsNone(mf.resolve(self.db, BASE)[0])
            self.assertEqual(read.call_count, 2)
            self.out.write_bytes(raw)
            self.assertTrue(mf.resolve(self.db, BASE)[0])

    def test_integrity_agent_and_customer_isolation(self):
        self.assertIsNone(mf.resolve(self.db,BASE)[0])
        mf.publish(RAW,"job",POLICY)
        with patch.dict(os.environ, ERP_REBATE_AGENT_ID="101"):
            self.assertIsNone(mf.resolve(self.db,BASE)[0])
            with self.assertRaises(ValueError):
                mf.publish(ZERO, "job2",POLICY)
        for mismatch in [dict(client="乙"),dict(account_id="222"),dict(product="巨量营销")]:
            self.assertIsNone(mf.resolve(self.db,dict(BASE,**mismatch))[0])
        self.out.write_bytes(self.out.read_bytes().replace(b"1001",b"1002"))
        self.assertIsNone(mf.resolve(self.db, BASE)[0])

    def test_untrusted_jobs_cannot_trigger_download(self):
        for n, changes in enumerate([dict(agent_id="99"),dict(confirmed=1),dict(reference="前测"),
                                     dict(source="other"),dict(url="https://invalid.test")]):
            self.ticket(f"2026-01-02--job{n}", **dict(dict(source="official"),**changes))
        self.ticket("2026-02-30--bad",source="official")
        ticket = self.ticket("2026-01-03--wrong_day")
        ticket.with_suffix(".csv").write_bytes(RAW)
        with patch.object(rebate_source,"_download",return_value=RAW) as download:
            mq.run_batch(self.inbox,download=True)
            download.assert_not_called()
            self.assertFalse(self.out.exists())


    def test_queue_keeps_bad_tickets_without_blocking_new_arrivals(self):
        for n in range(10):
            self.ticket(f"2026-01-01--bad{n}")
        self.assertEqual((0,10), mq.run_batch(self.inbox))
        ticket = self.ticket()
        ticket.with_suffix(".csv").write_bytes(RAW)
        self.assertEqual((1,9), mq.run_batch(self.inbox))
        self.assertEqual(len(mf.resolve(self.db,BASE)[0]),2)

    def test_no_symlinks_or_unconfirmed_remote_side_effects(self):
        ticket = self.ticket()
        outside = self.folder / "untrusted.csv"
        outside.write_bytes(RAW)
        ticket.with_suffix(".csv").symlink_to(outside)
        self.assertEqual((0,1), mq.run_batch(self.inbox))
        self.assertFalse(self.out.exists())
        mf.publish(RAW, "initial", POLICY)
        with patch.object(rebate_source, "_download") as get:
            with self.assertRaises(ValueError):
                mf.acquire("job3", "不相同的版本")
            get.assert_not_called()

    def test_isolate_unconfigured_agent_and_unknown_labels(self):
        with patch.dict(os.environ, ERP_MATERIAL_FILE=""):
            rows, reason = mf.resolve(self.db, BASE)
            self.assertIsNone(rows)
            self.assertIn("官方返点明细", reason)
            self.assertIn("独立只读授权", reason)
        self.ticket(source="official")
        with patch.object(rebate_source, "_download", return_value=RAW.replace(b",Y",b",?")):
            self.assertEqual((0,1), mq.run_batch(self.inbox, download=True))
            self.assertFalse(self.out.exists())

    def test_agent_auto_trial_without_ledger_or_customer_terms(self):
        days = {day: [dict(advertiser_id="111", customer="甲", company_id="51",
                           mismatch=False, cost_cents=2000)] for day in (BASE["ref_start"], BASE["start"])}
        data = dict(BASE, algorithm="auto_2026")
        with patch.object(rebate_source,"_download",side_effect=AssertionError("Web must never download")):
            missing = agent_read.profit(dict(days=days),data)
            self.assertIsNone(missing["material"])
            self.assertEqual(missing["known_platform_cents"],0)
            mf.publish(RAW,"job",POLICY)
            checked = agent_read.profit(dict(days=days),data)
            self.assertEqual((checked["material"],checked["known_platform_cents"]), (50,50))
            self.assertIsNone(checked["customer"])
            self.assertIsNone(checked["profit"])
            self.assertIsNone(checked["version"])
            self.assertNotIn("1234567890123456789",json.dumps(checked))
            days[BASE["start"]][0]["cost_cents"] = 2200
            stale = agent_read.profit(dict(days=days),data)
            self.assertIsNone(stale["material"])
            self.assertEqual(stale["known_platform_cents"],18)
            self.assertIn("不符",stale["material_source"])
