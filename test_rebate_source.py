"""Synthetic source contracts, fake HTTPS, and isolated read-only ledger comparisons."""
from contextlib import closing
import io
import json
import os
import secrets
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import ads
import rebate_source as source
import server


CFG = dict(columns=dict(day="日期",account_id="账户",material_id="素材",cost="金额",quality="优质",first="首发"),
           unit="yuan",encoding="utf-8-sig",quality=dict(yes="是",no="否"),first=dict(yes="Y",no="N"))
ENV = dict(ERP_DEMO="0",ERP_REBATE_AGENT_ID="100",ERP_REBATE_MAPPING=json.dumps(CFG),
           ERP_REBATE_ACCESS_TOKEN="fake-credential")
HEADER = "日期,账户,素材,金额,优质,首发\r\n"
A = "2026-01-02,111,1234567890123456789,10.01,是,Y\r\n"
B = "2026-01-02,111,987,9.99,否,N\r\n"
OTHER = "2026-01-02,222,666,20.00,否,N\r\n"
RAW = (HEADER+A+B+A+OTHER).encode("utf-8-sig")
JOB = dict(client="甲",task_id="rebate-001",reference="合同第 3 版",confirmed=True)
QUOTE = dict(client="甲",ref_start="2026-01-01",ref_end="2026-01-01",
             start="2026-01-02",end="2026-01-02",customer_bps=100,account_ids=["111"])


def fill(db):
    for client, key in [("甲","111"),("乙","222")]:
        ads.account(db,dict(client=client,account_id=key,wallet_id=key,start_date="2026-01-01"))
        for day, amount in [("2026-01-01",2000), ("2026-01-02",2000), ("2026-01-03",0)]:
            ads.spend_row(db,dict(account_id=key,date=day,spend=amount,eligible=0))


def zipped(*contents):
    out=io.BytesIO()
    with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as archive:
        for index, data in enumerate(contents):
            archive.writestr(str(index)+".csv",data)
    return out.getvalue()


class RebateSourceTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ,ENV)
        env.start()
        self.addCleanup(env.stop)
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(server.AUTH_SCHEMA)
        ads.init(db)
        source.init(db)
        self.admin = dict(role="admin",name="管")
        self.finance = dict(role="finance",name="财")
        with db:
            db.execute("INSERT INTO erp_settings VALUES('mode','production')")
            db.execute("INSERT INTO erp_users VALUES(1,'管','','admin')")
            fill(db)

    def submit(self,**changes):
        with self.db:
            return source.api(self.db,"POST",dict(JOB,**changes),self.admin)

    def state(self,**changes):
        return source.api(self.db,"GET",{"client":"甲",**changes},self.finance)

    def run_job(self,raw=RAW,**changes):
        reply=self.submit(**changes)
        def download(agent,task):
            self.assertFalse(self.db.in_transaction)
            return raw
        with patch.object(source,"_download",side_effect=download) as stub:
            self.assertTrue(source.process_one(self.db))
            self.assertFalse(source.process_one(self.db))
            stub.assert_called_once()
        return reply["id"]

    def test_http_contract_no_redirect_json_or_secrets(self):
        with patch.object(source.http.client,"HTTPSConnection") as https:
            conn=https.return_value
            response=conn.getresponse.return_value
            response.getheader.side_effect=lambda key,default:default
            response.status=200
            response.read.return_value=RAW
            self.assertEqual(source._download("100","a-b"),RAW)
            https.assert_called_once_with("api.oceanengine.com",timeout=15)
            conn.request.assert_called_once_with("GET",
                "/open_api/2/file/rebate/common_download/download_file/?agent_id=100&task_id=a-b",
                headers={"Access-Token":"fake-credential","Accept-Encoding":"identity"})
            for status,raw in [(302,RAW),(401,RAW),(200,b'{"code":0,"data":{}}'),
                               (200,b"x"*(source.LIMIT+1)),(200,b"")]:
                response.status=status
                response.read.return_value=raw
                with self.assertRaises(source.InvalidReport):
                    source._download("100","a-b")
            self.assertEqual(conn.request.call_count,6)

    def test_explicit_mapping_conflicts_malformed_archive_and_unknowns(self):
        rows, duplicates=source.parse(zipped(RAW),CFG)
        self.assertEqual((len(rows),duplicates,rows[0]["cost_cents"]),(3,1,1001))
        self.assertEqual(rows[0]["material_id"],"1234567890123456789")
        for bad in (A.replace("是","未知"),A.replace("10.01","10.001"),A.replace("111","1.11e2"),
                    A+A.replace("是","否"),A.replace("Y",""),A.replace("Y","UNKNOWN"),
                    A.replace("2026-01-02","2026-02-30")):
            with self.assertRaises(source.InvalidReport):
                source.parse((HEADER+bad).encode(),CFG)
        for raw in (HEADER.encode(),zipped(RAW,RAW),zipped(b"x"*(source.LIMIT+1)),
                    b"PKbroken",("前测,"+HEADER+"Y,"+A).encode(),RAW.replace(b"111",b"=111")):
            with self.assertRaises(source.InvalidReport):
                source.parse(raw,CFG)
        fen=dict(CFG,unit="fen",encoding="gb18030")
        self.assertEqual(source.parse((HEADER+A.replace("10.01","1001")).encode("gb18030"),fen)[0][0]["cost_cents"],1001)

    def test_worker_idempotent_and_preview_save_proof(self):
        self.submit()
        self.assertTrue(self.submit()["duplicate"])
        batch=self.run_job()
        self.assertTrue(self.submit()["duplicate"])
        state=self.state()
        self.assertNotIn("fake-credential",json.dumps(state))
        self.assertEqual(len(state["rows"]),1)
        row=state["rows"][0]
        self.assertEqual(row["state"],"ready")
        summary=row["summary"]
        self.assertEqual([summary[k] for k in ("rows","total_cents","overlap_cents","duplicates","excluded")],
                         [2,2000,1001,1,1])
        with self.assertRaisesRegex(ValueError,"依据"):
            self.submit(reference="另一份")
        params=dict(QUOTE,rebate_batch=batch,_actor="财")
        preview=source.profit(self.db,params)
        self.assertEqual((preview["material"],preview["profit"]),(50,30))
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_profit_snapshots").fetchone()[0],0)
        save=dict(params,version=preview["version"])
        with self.db:
            result=source.profit(self.db,save,save=True)
            again=source.profit(self.db,save,save=True)
        self.assertEqual(result["id"],again["id"])
        self.assertEqual(self.state(version=result["version"])["rows"][0]["id"],batch)
        self.assertEqual(self.state(client="乙",version=result["version"])["rows"],[])
        copy=self.run_job(task_id="second")
        with self.assertRaisesRegex(ValueError,"版本已变化"):
            source.profit(self.db,dict(save,rebate_batch=copy),save=True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_rebate_files").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_rebate_proofs").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT sum(spend) FROM ad_spend").fetchone()[0],8000)

    def test_zero_reference_official_batch_is_preview_only(self):
        batch = self.run_job()
        params = dict(QUOTE, rebate_batch=batch, _actor="财")
        old_token = source.profit(self.db, params)["version"]
        with self.db:
            ads.spend_row(self.db, dict(date="2026-01-01", account_id="111", spend=0, eligible=0))
        preview = source.profit(self.db, params)
        self.assertTrue(preview["policy_pending"])
        self.assertIsNone(preview["version"])
        self.assertEqual([s["profit"] for s in preview["scenarios"]], [36, 50])
        for data in (params, dict(params, version=old_token)):
            with self.assertRaisesRegex(ValueError, "政策待确认"):
                source.profit(self.db, data, save=True)
        for table in ("ad_profit_snapshots", "ad_rebate_proofs", "ad_profit_materials"):
            self.assertEqual(self.db.execute("SELECT count(*) FROM "+table).fetchone()[0], 0)

    def test_mismatched_ledger_pending_missing_scope_and_tamper(self):
        batch=self.run_job()
        params=dict(QUOTE,rebate_batch=batch,_actor="财")
        for change in (dict(client="乙"),dict(account_ids=["222"]),dict(quality_bps=0),
                       dict(material_rows=[]),dict(rebate_batch=True),dict(end="2026-01-03")):
            with self.assertRaises(ValueError):
                source.profit(self.db,dict(params,**change))
        version=source.profit(self.db,params)["version"]
        with self.db:
            ads.spend_row(self.db,dict(date="2026-01-02",account_id="111",spend=2001,eligible=0))
        with self.assertRaisesRegex(ValueError,"不一致"):
            source.profit(self.db,dict(params,version=version),save=True)
        with self.db:
            ads.spend_row(self.db,dict(date="2026-01-02",account_id="111",spend=2000,eligible=0))
        with self.assertRaisesRegex(ValueError,"版本已变化"):
            source.profit(self.db,dict(params,version=version),save=True)
        import qianchuan_import
        qianchuan_import.apply_daily(self.db,[dict(advertiser_id="111",day="2026-01-02",cost_cents=2100)])
        pending=source.profit(self.db,params)
        self.assertEqual(pending["unresolved"],1)
        with self.assertRaisesRegex(ValueError,"千川"):
            source.profit(self.db,dict(params,version=pending["version"]),save=True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ad_rebate_proofs").fetchone()[0],0)
        with self.db:
            self.db.execute("UPDATE ad_rebate_files SET evidence='[]'")
        with self.assertRaisesRegex(ValueError,"摘要"):
            source.profit(self.db,params)

    def test_failure_redacted_retry_rollback_and_disabled_admin(self):
        self.submit()
        with patch.object(source,"_download",side_effect=OSError("fake-credential")):
            source.process_one(self.db)
        self.assertNotIn("fake-credential",json.dumps(self.state()))
        self.assertEqual(self.state()["rows"][0]["state"],"failed")
        self.run_job()
        self.assertEqual(self.state()["rows"][0]["state"],"ready")
        self.submit(task_id="next")
        with self.db:
            self.db.execute("INSERT INTO erp_disabled_users VALUES(1)")
        with patch.object(source,"_download") as stub:
            source.process_one(self.db)
            stub.assert_not_called()
        self.assertEqual(self.state()["rows"][0]["state"],"failed")

    def test_missing_or_changed_config_forbidden_and_demo(self):
        for cfg in ("",json.dumps(dict(CFG,first=dict(yes="YES",no="UNKNOWN")))):
            with patch.dict(os.environ,ERP_REBATE_MAPPING=cfg):
                self.assertFalse(self.state()["configured"])
                with self.assertRaises(source.InvalidReport):
                    self.submit()
        for changes in (dict(url="https://example.com"),dict(reference="前测"),dict(confirmed=1),dict(task_id="x?y")):
            with self.assertRaises(ValueError):
                self.submit(**changes)
        for who,method in [(self.finance,"POST"),(dict(role="operations"),"GET")]:
            with self.assertRaises(server.ResponseError):
                source.api(self.db,method,JOB,who)
        self.submit()
        with patch.object(source,"_download") as stub:
            with patch.dict(os.environ,ERP_DEMO="1"):
                with self.assertRaises(server.ResponseError):
                    self.state()
                self.assertFalse(source.process_one(self.db))
            with patch.dict(os.environ,ERP_REBATE_AGENT_ID="999"):
                self.assertTrue(source.process_one(self.db))
            stub.assert_not_called()
        self.assertEqual(self.state()["rows"][0]["state"],"failed")


class RebateHTTPTests(unittest.TestCase):
    def test_isolated_http_worker_and_finance_save(self):
        from qa.accept_http import HTTP
        from urllib.parse import urlencode
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        admin=dict(username="manager",password=secrets.token_urlsafe(24))
        user=dict(username="staff",password=secrets.token_urlsafe(24))
        settings=patch.dict(os.environ,**ENV,ERP_DB=os.path.join(directory.name,"qa.sqlite3"),
                            ERP_ADMIN_USER=admin["username"],ERP_ADMIN_PASSWORD=admin["password"])
        settings.start()
        self.addCleanup(settings.stop)
        server.initialize()
        with closing(server.connect()) as db,db:
            fill(db)
        h=HTTP("pair")
        self.addCleanup(h.close)
        api=h.call
        path="/api/rebate-source"
        listing=path+"?"+urlencode(dict(client="甲"))
        endpoint="/api/ads/profit-preview"
        api(listing,expected=401)
        api("/api/login",admin)
        api(path,JOB,expected=403,use_csrf=False)
        reply=api(path,dict(JOB,_actor="伪造"))
        self.assertEqual(reply["state"],"queued")
        with patch.object(source,"_download",return_value=RAW):
            self.assertTrue(source.run_once())
        result=api(listing)["rows"][0]
        self.assertEqual((result["state"],result["actor"]),("ready","manager"))
        q=dict(QUOTE,rebate_batch=reply["id"])
        api("/api/staff/credentials",dict(user,operation="create"))
        api("/api/logout",{})
        api("/api/login",user)
        api(listing,expected=403)
        api(endpoint,q,expected=403)
        api("/api/logout",{})
        api("/api/login",admin)
        api("/api/staff",dict(username=user["username"],role="finance"))
        api("/api/logout",{})
        api("/api/login",user)
        api(path,JOB,expected=403)
        api(listing)
        preview=api(endpoint,q)
        self.assertEqual(preview["material"],50)
        saved=api("/api/ads/profits",dict(q,version=preview["version"]))
        self.assertEqual(saved["actor"],"staff")
        proof=api(listing+"&version="+saved["version"])["rows"]
        self.assertEqual([r["task_id"] for r in proof],[JOB["task_id"]])
        self.assertNotIn(ENV["ERP_REBATE_ACCESS_TOKEN"],json.dumps([h.log,proof]))
