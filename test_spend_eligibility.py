"""Unknown rebate eligibility is distinct from an explicitly verified zero."""
import os
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

import feishu_sheet_import
import integration_api
import jobs
import server
from test_server import Browser


class SpendEligibility(unittest.TestCase):
    row = dict(account_id="CHECK", date="2026-01-01", spend=100)

    def test_direct_writes_and_preview_cannot_default_to_gross_spend(self):
        import sqlite3
        import ads
        import batch_guard
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory=sqlite3.Row
            ads.init(db)
            ads.account(db,dict(account_id="CHECK",wallet_id="WC",client="甲",start_date=self.row["date"]))
            with self.assertRaisesRegex(ValueError,"合格消耗"):
                ads.spend_row(db,self.row)
            with self.assertRaisesRegex(ValueError,"合格消耗"):
                batch_guard.signature(db,'spend',[(2,self.row)],'example','tester',None,None)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ad_spend").fetchone()[0],0)

    def test_csv_and_sheet_require_verified_amount(self):
        header = "account_id,date,spend"
        row = "CHECK,2026-01-01,100"
        for csv in (f"{header}\n{row}", f"{header},eligible\n{row}, ", f"{header},eligible\n{row},101"):
            with self.subTest(csv=csv), self.assertRaises(ValueError):
                jobs.prepare_csv("spend", csv)
        with self.assertRaises(ValueError):
            feishu_sheet_import.encode_records("spend", [header.split(","), row.split(",")], 1)
        for amount in (0, 80, 100):
            rows = jobs.prepare_csv("spend", f"{header},eligible\n{row},{amount}")
            self.assertEqual(rows[0][1]["eligible"], amount)

    @patch.dict(os.environ, ERP_IMPORT_KINDS="spend")
    def test_json_batch_without_eligibility_cannot_be_previewed(self):
        for fields in ({}, {"eligible":None}, {"eligible":False}, {"eligible":101}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                integration_api.prepare(dict(kind="spend",rows=[dict(self.row,eligible=0),{**self.row,**fields}]))
        self.assertEqual(integration_api.prepare(dict(kind="spend",rows=[dict(self.row,eligible=0)]))[1][0][1]["eligible"], 0)

    def test_web_write_does_not_infer_eligibility(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,ERP_DEMO="1",ERP_DB=root+"/demo.db"):
            server.initialize()
            ui=Browser()
            self.assertEqual(ui.call("/api/login",dict(demo=True),host="localhost")[0],200)
            self.assertEqual(ui.call("/api/ads/accounts",dict(account_id="CHECK",client="甲",
                wallet_id="WC",start_date=self.row["date"]))[0],200)
            for fields in ({}, {"eligible":None}, {"eligible":""}):
                self.assertEqual(ui.call("/api/ads/spend",{**self.row,**fields})[0],400)
            self.assertEqual(ui.call("/api/ads/spend",dict(self.row,eligible=0))[0],200)
            with closing(server.connect()) as db:
                result=db.execute("SELECT spend,eligible FROM ad_spend WHERE account_id='CHECK'").fetchone()
                self.assertEqual(tuple(result),(100,0))
