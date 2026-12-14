"""Verify Feishu range boundaries, type safety and ERP HTTP batch idempotency."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from erp_cli import Client, ClientError
import feishu_sheet_import as imp
from qa.accept_http import HTTP
import server
import trade


class FeishuSheetImport(unittest.TestCase):
    def setUp(self):
        self.args = argparse.Namespace(range="A1:D2", kind="accounts", spreadsheet_token="TrainingSheet",
                                       sheet_id="example", apply=False, expect_digest=None)
        self.grid = [["account_id","client","wallet_id","start_date"],
                     ["00000000000000001234","训练客户","TRAIN-WALLET","2026-12-01"]]

    def fixture(self):
        return {"ok":True, "data":{"spreadsheetToken":"TrainingSheet","valueRange":{
            "range":"example!A1:D2", "majorDimension":"ROWS", "revision":3,
            "values":[list(row) for row in self.grid]}}}

    def test_real_http_digest_and_replay(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        cfg = {"ERP_DEMO":"1","ERP_DB":str(Path(root.name)/"db"),"ERP_IMPORT_TOKEN":secrets.token_urlsafe(32),
               "ERP_IMPORT_KINDS":"accounts","ERP_SECURE_COOKIE":"0"}
        with patch.dict(os.environ,cfg):
            server.initialize()
            service = HTTP("tcp")
            self.addCleanup(service.close)
            client = Client(f"http://127.0.0.1:{service.srv.server_port}")
            def read(cmd, **kwargs):
                self.assertEqual(cmd[:3],["lark-cli","api","GET"])
                self.assertNotIn("ERP_IMPORT_TOKEN",kwargs["env"])
                self.assertNotIn("ERP_DB",kwargs["env"])
                return subprocess.CompletedProcess(cmd,0,stdout=json.dumps(self.fixture()).encode())
            with patch.object(imp.subprocess,"run",side_effect=read):
                view = imp.import_range(self.args, client)
                self.assertEqual((view["row_count"],view["mode"]),(1,"preview"))
                self.args.apply = True
                self.args.preview_token = view["preview_token"]
                self.args.expect_digest = "changed"
                with self.assertRaisesRegex(ValueError,"摘要"):
                    imp.import_range(self.args, client)
                self.args.expect_digest = view["digest"]
                a = imp.import_range(self.args, client)["receipt"]
                b = imp.import_range(self.args, client)["receipt"]
                self.assertEqual((a["count"],a["duplicate"],b["id"],b["duplicate"]),(1,False,a["id"],True))
            with contextlib.closing(server.connect()) as db:
                self.assertEqual(db.execute("SELECT client FROM ad_accounts WHERE account_id=?",
                                             (self.grid[1][0],)).fetchone()[0],"训练客户")

    def test_real_http_stale_preview_and_explicit_return_to_original(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        cfg = {"ERP_DEMO":"1", "ERP_DB":str(Path(root.name)/"db"),
               "ERP_IMPORT_TOKEN":secrets.token_urlsafe(32), "ERP_IMPORT_KINDS":"spend"}
        with patch.dict(os.environ,cfg):
            server.initialize()
            service = HTTP("tcp")
            self.addCleanup(service.close)
            client = Client(f"http://127.0.0.1:{service.srv.server_port}")
            day = trade.today().isoformat()
            def preview(amount, revision=None):
                args = argparse.Namespace(**vars(self.args))
                args.range, args.kind = "A1:D2", "spend"
                if revision:
                    args.revision_id, args.revision_reason = revision, "恢复已核实金额"
                grid = [["account_id","date","spend","eligible"],["QC-20168",day,amount,amount]]
                with patch.object(imp,"read_range",return_value=(grid, 1)):
                    result = imp.import_range(args,client)
                args.apply = True
                args.preview_token, args.expect_digest = result["preview_token"], result["digest"]
                def apply():
                    with patch.object(imp,"read_range",return_value=(grid,1)):
                        return imp.import_range(args,client)["receipt"]
                return apply

            preview(12345)()
            stale = preview(14444)
            preview(13000)()
            with self.assertRaisesRegex(ClientError,"预览"):
                stale()
            corrected = preview(12345, "spend-dec-01")
            receipt, retry = corrected(), corrected()
            self.assertFalse(receipt["duplicate"])
            self.assertTrue(retry["duplicate"])
            self.assertEqual(receipt["id"],retry["id"])
            with contextlib.closing(server.connect()) as db:
                self.assertEqual(db.execute("SELECT spend FROM ad_spend WHERE account_id='QC-20168' "
                                            "AND date=?", (day,)).fetchone()[0],12345)

    def test_truncation_and_shape_must_fail_before_import(self):
        for issue in ("truncated","missing_row","range","missing_column","formula","bad_type"):
            with self.subTest(issue=issue):
                envelope = self.fixture()
                data = envelope["data"]["valueRange"]
                if issue == "truncated":
                    envelope["data"]["has_more"] = True
                elif issue == "missing_row":
                    data["values"].pop()
                elif issue == "range":
                    data["range"] = "example!A4:D5"
                elif issue == "missing_column":
                    data["values"][0].pop()
                elif issue == "formula":
                    data["values"][1][2] = "=B2"
                else:
                    data["values"][1][0] = 12345678901234567
                fake = subprocess.CompletedProcess([],0,stdout=json.dumps(envelope).encode())
                with patch.object(imp.subprocess,"run",return_value=fake), self.assertRaises(ValueError):
                    imp.import_range(self.args,None)

    def test_blank_rows_amounts_and_invalid_headers(self):
        header = ["date","account_id","spend","eligible"]
        grid = [header, [None]*4, ["2026-12-10","A","0",None]]
        with self.assertRaisesRegex(ValueError,"eligible"):
            imp.encode_records("spend",grid,1)
        grid[-1][-1] = 0
        self.assertEqual(imp.encode_records("spend",grid,1)["rows"],
                         [{"date":"2026-12-10","account_id":"A","spend":0,"eligible":0}])
        for bad in (True,-5,12.5,"100元","1.25"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                imp.encode_records("spend",[header,["2026-12-10","A",bad,0]],1)
        for date, ident in (("2026-14-32","A"),("2026-12-10","合计")):
            with self.subTest(date=date, ident=ident), self.assertRaises(ValueError):
                imp.encode_records("spend",[header,[date,ident,50,50]],1)
        with self.assertRaises(ValueError):
            imp.encode_records("spend",[["account_id","date","spend","spend"],["A","2026-12-10",1,1]],1)
