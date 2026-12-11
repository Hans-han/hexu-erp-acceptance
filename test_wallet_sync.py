import csv
from datetime import datetime
from decimal import Decimal
import io
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
from wallet_sync import fetch, publish, snapshots, schema, SHANGHAI

class WalletSyncTests(unittest.TestCase):
    def setUp(self):
        self.config={"account_id":"1234","account_type":"QIANCHUAN","wallets":{"90":"W-A","81":"W-B"},
                     "mapping":{"records":"list","wallet_id":"id","available_balance":"funds.available","unit":"yuan"}}
        self.records={"list":[{"id":90,"funds":{"available":"100.01","frozen":"500.00"}},
                              {"id":"81","funds":{"available":Decimal("0")}}]}
        self.time=datetime(2026,5,10,8,32, tzinfo=SHANGHAI)

    def test_read_request_and_explicit_amount_scope(self):
        def opener(req,timeout):
            url=urlsplit(req.full_url)
            self.assertEqual((req.get_method(),url.hostname),("GET","api.oceanengine.com"))
            self.assertEqual(req.headers["Access-token"],"unit-test-token")
            query=parse_qs(url.query)
            self.assertEqual(query["account_type"],["QIANCHUAN"])
            self.assertEqual(json.loads(query["wallet_id_list"][0]),[90,81])
            return io.BytesIO(json.dumps({"code":0,"data":self.records},default=str).encode())
        data=fetch(self.config,"unit-test-token",opener)
        self.assertEqual(schema(data)["list"][0]["funds"]["available"],"string")
        rows=snapshots(self.config,data,self.time)
        self.assertEqual([r["balance"] for r in rows],[0,10001])
        with tempfile.TemporaryDirectory() as folder:
            target=publish(folder,rows)
            with target.open(newline="",encoding="utf8") as f:
                output=list(csv.DictReader(f))
            self.assertEqual((output[1]["wallet_id"],output[1]["observed_at"]),("W-A","2026-05-10T08:32:00.000000+08:00"))
            self.assertEqual(target,publish(folder,rows))
            self.assertEqual(list((Path(folder)/"wallets").iterdir()),[target])

    def test_snapshots_reach_the_worker_importer(self):
        import ads
        import jobs
        import sqlite3
        db=sqlite3.connect(":memory:")
        db.row_factory=sqlite3.Row
        try:
            ads.init(db)
            jobs.init(db)
            for remote,local in self.config["wallets"].items():
                ads.account(db,{"account_id":remote,"client":"integration","wallet_id":local,"start_date":"2026-05-01"})
            with tempfile.TemporaryDirectory() as folder:
                publish(folder,snapshots(self.config,self.records,self.time))
                jobs.scan_feed(db,folder)
                jobs.scan_feed(db,folder)
            rows=ads.report(db,self.time.date(),self.time.date())
            self.assertEqual(rows["totals"]["balance"],10001)
            self.assertEqual(db.execute("SELECT count(*) FROM job_imports").fetchone()[0],1)
        finally:
            db.close()

    def test_incomplete_or_unauthorized_snapshot_is_rejected(self):
        primary=self.records["list"][0]
        for bad in [[primary],[primary,primary],[{"id":99,"funds":{"available":1}}],
                    [{"id":90,"funds":{"available":"0.001"}},self.records["list"][1]],
                    [{"id":90,"funds":{"other":1}},self.records["list"][1]]]:
            with self.assertRaises(ValueError):
                snapshots(self.config,{"list":bad},self.time)
        with self.assertRaisesRegex(ValueError,"错误码 40001"):
            fetch(self.config,"fixture",lambda *a,**kw:io.BytesIO(b'{"code":40001,"data":{}}'))

if __name__=="__main__":
    unittest.main()
