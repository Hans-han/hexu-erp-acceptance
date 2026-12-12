import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

import ads
import jobs
import wallet_history_sync as sync


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.config = dict(kind="rebate", wallets={"R1":"RETURN-1"},
                           mapping=dict(unit="yuan",wallet_id="id",available_balance="usable",observed_at="time"))
        self.first = dict(id="R1",usable="100.01",time="2026-02-28T16:05:00Z")
        self.last = dict(id="R1",usable="0",time="2026-03-02T00:05:00+08:00")
        self.batch = (self.config,"2026-03-01","2026-03-02")
        self.endpoint = "https://example.invalid/report"

    def test_cursor_and_timezone(self):
        calls = []
        def read(req, timeout):
            self.assertEqual(req.get_method(),"GET")
            self.assertEqual(req.headers["Authorization"],"Bearer test")
            params = parse_qs(urlsplit(req.full_url).query)
            self.assertEqual(params["kind"],["rebate"])
            self.assertEqual(json.loads(params["wallet_ids"][0]),["R1"])
            calls.append(params)
            if len(calls)==2:
                self.assertEqual(params["cursor"],["page-2"])
            reply = dict(code=0,rows=[self.first if len(calls)==1 else self.last],
                         next_cursor="page-2" if len(calls)==1 else None)
            response = io.BytesIO(json.dumps(reply).encode())
            response.status = 200
            return response
        rows = sync.prepare(*self.batch,sync.gateway_records(*self.batch,self.endpoint,"test",read))
        self.assertEqual([(r["date"],r["balance"]) for r in rows],[("2026-03-01",10001),("2026-03-02",0)])

    def test_no_partial_gateway_batch(self):
        def loop(req,timeout):
            response=io.BytesIO(b'{"code":0,"rows":[{}],"next_cursor":"repeat"}')
            response.status=200
            return response
        for url in ("http://example.invalid","https://user@example.invalid","https://example.invalid?a=b",self.endpoint):
            with self.assertRaises(ValueError):
                list(sync.gateway_records(*self.batch,url,"test",loop))
        for invalid in (dict(id="unknown"),dict(time="2026-03-03T01:00:00Z"),dict(usable="0.001"),
                        dict(usable=True),dict(time="2026-03-01T01:00:00")):
            with self.assertRaises(ValueError):
                sync.prepare(*self.batch,[dict(self.first,**invalid),self.last])
        with self.assertRaises(ValueError):
            sync.prepare(*self.batch,[self.first,self.first])

    def test_json_csv_and_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config, path, report = root/"config.json",root/"history.csv",root/"history.json"
            config.write_text(json.dumps(self.config))
            report.write_text(json.dumps([self.last,self.first]))
            history = "id,usable,time\nR1,100.01,2026-02-28T16:05:00Z\n"
            path.write_text(history)
            command = ["--config",str(config),"--file",str(path),"--start",self.batch[1],"--end",self.batch[2]]
            publish = command+["--feed",tmp]
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sync.main(publish),1)
                path.write_text(history+"R1,0,2026-03-02T00:05:00+08:00\n")
                self.assertEqual(sync.main(command),0)
                self.assertFalse((root/"wallets").exists())
                self.assertEqual(sync.main(publish),0)
                publish[3]=str(report)
                self.assertEqual(sync.main(publish),0)
            self.assertEqual(len(list((root/"wallets").glob("*.csv"))),1)
            db=sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            db.row_factory=sqlite3.Row
            ads.init(db)
            jobs.init(db)
            ads.account(db,dict(client="甲",wallet_id="RETURN-1",account_id="A1",start_date=self.batch[1]))
            jobs.scan_feed(db,tmp)
            self.assertEqual([r[0] for r in db.execute("SELECT balance FROM ad_wallets ORDER BY date")],[10001,0])
