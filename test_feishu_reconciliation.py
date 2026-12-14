"""Exercise Feishu previews and month-opening summaries without external sends."""
import argparse
from datetime import date, timedelta
import os
import sqlite3
import unittest
from unittest.mock import Mock, patch

import ads
import feishu_sheet_import as sheet
import jobs
import notifications
import trade


class SheetCorrectionTests(unittest.TestCase):
    def setUp(self):
        parser = argparse.ArgumentParser()
        sheet.add_arguments(parser.add_subparsers())
        self.args = parser.parse_args(["sheet-import", "--spreadsheet-token", "sheet", "--sheet-id", "tab",
                                       "--range", "A1:D2", "--kind", "spend", "--revision-id", "dec-fix-001",
                                       "--revision-reason", "核对上游账单"])
        self.client = Mock()
        self.client.request.side_effect = [{"x-import-preview":True}, {"preview_token":"preview-one"}]
        env = patch.dict(os.environ, {"ERP_IMPORT_TOKEN":"test-only"*5})
        env.start()
        self.addCleanup(env.stop)
        self.grid = [["account_id","date","spend","eligible"],["A","2026-11-30",12345,12000]]
        read = patch.object(sheet, "read_range", return_value=(self.grid, 3))
        read.start()
        self.addCleanup(read.stop)

    def test_revision_reason_and_sheet_values_must_match_preview(self):
        view = sheet.import_range(self.args, self.client)
        sent = self.client.request.call_args.kwargs["data"]
        self.assertIs(sent["preview"], True)
        self.assertEqual(sent["revision_id"], self.args.revision_id)
        self.assertEqual(sent["revision_reason"], self.args.revision_reason)
        self.args.apply = True
        self.args.expect_digest = view["digest"]
        with self.assertRaisesRegex(ValueError, "preview-token"):
            sheet.import_range(self.args,self.client)
        self.args.preview_token = view["preview_token"]
        self.args.revision_reason = "更改原因"
        with self.assertRaisesRegex(ValueError, "摘要"):
            sheet.import_range(self.args,self.client)
        self.args.revision_reason = sent["revision_reason"]
        self.grid[1][2] = 13000
        with self.assertRaisesRegex(ValueError, "摘要"):
            sheet.import_range(self.args,self.client)
        self.grid[1][2] = 12345
        self.client.request.side_effect = [{"x-import-preview":True}, ValueError("预览失效")]
        with self.assertRaisesRegex(ValueError, "预览失效"):
            sheet.import_range(self.args,self.client)
        self.assertEqual(self.client.request.call_count,4)
        applied = self.client.request.call_args.kwargs["data"]
        self.assertNotIn("preview", applied)
        self.assertEqual(applied["preview_token"], "preview-one")

    def test_old_server_never_receives_preview_rows(self):
        self.client.request.side_effect = [{}]
        with self.assertRaisesRegex(ValueError, "不支持安全预览"):
            sheet.import_range(self.args,self.client)
        self.client.request.assert_called_once_with("/api/openapi.json")

    def test_no_implicit_revision_or_unpaired_reason(self):
        self.args.revision_reason = None
        with self.assertRaisesRegex(ValueError, "修订编号"):
            sheet.import_range(self.args, self.client)
        self.args.revision_id = None
        with patch.dict(os.environ, {"ERP_IMPORT_TOKEN":""}):
            view = sheet.import_range(self.args,self.client)
            self.assertTrue(view["local_only"])
            self.assertNotIn("preview_token",view)
        self.client.request.assert_not_called()


class MonthOpeningTests(unittest.TestCase):
    def test_earliest_snapshot_and_prior_month_total_on_first_day(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        trade.init(db)
        ads.init(db)
        jobs.init(db)
        for account, time in (("A","08:31:07"), ("B","09:02:03")):
            ads.account(db,dict(client="甲", account_id=account, start_date="2026-11-01", wallet_id=account))
            for i in range(30):
                day = (date(2026,11,1) + timedelta(days=i)).isoformat()
                ads.spend_row(db,dict(account_id=account,date=day,spend=5000,eligible=5000))
            ads.wallet_snapshot(db,dict(wallet_id=account,balance=61728,date="2026-12-01",
                                        observed_at="2026-12-01T"+time+"+08:00"))
        def render():
            blob, _ = jobs.report_data(db,"ads","2026-11-30","2026-11-30","2026-12-01")
            return notifications.render(blob,1,"2026-12-01","2026-11-30")
        msg = render()
        for expected in ("上月", "3,000.00", "本月尚无完整投放日", "08:31:07", "1,234.56"):
            self.assertIn(expected,msg)
        self.assertNotIn("本月 0.00",msg)
        db.execute("UPDATE ad_wallets SET observed_at=NULL WHERE wallet_id='B'")
        self.assertIn("时点待补",render())
