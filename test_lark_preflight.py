import contextlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import erp_cli
import lark_preflight as pre
from qa.accept_http import HTTP
import server


class BotPreflight(unittest.TestCase):
    def test_actual_erp_requires_viewer_and_can_read_and_logout(self):
        user = "test-viewer"
        password = secrets.token_urlsafe(32)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "ERP_DEMO":"1","ERP_DB":str(Path(tmp)/"db"),"ERP_SECURE_COOKIE":"0",
                "ERP_FEISHU_ERP_USER":user,"ERP_FEISHU_ERP_PASSWORD":password}):
            server.initialize()
            with contextlib.closing(server.connect()) as db, db:
                db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                           (user,server.hash_password(password)))
            service = HTTP("tcp")
            try:
                with patch.dict(os.environ, {"ERP_URL":f"http://127.0.0.1:{service.srv.server_port}"}):
                    self.assertTrue(pre.erp_viewer_read())
                    with contextlib.closing(server.connect()) as db, db:
                        db.execute("UPDATE erp_users SET role='admin' WHERE name=?",(user,))
                    self.assertFalse(pre.erp_viewer_read())
                with contextlib.closing(server.connect()) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM erp_sessions").fetchone()[0],0)
            finally:
                service.close()

    def test_preview_never_consumes_or_sends_and_checks_provider_plan(self):
        def preview(args, stdin=""):
            self.assertIn("--dry-run",args)
            if args[0]=="event":
                return {"ok":True,"dry_run":True,"data":{"decision":{
                    "event_key":pre.EVENT,"identity":"bot","status":"ready"}}}
            mid=args[args.index("--message-id")+1]
            uid=args[args.index("--idempotency-key")+1]
            return {"ok":True,"identity":"bot","dry_run":True,"data":{"api":[{"method":"POST",
                "url":"/im/v1/messages/"+mid+"/reply","body":{"msg_type":"text","uuid":uid,
                "content":json.dumps({"text":stdin})}}]}}
        with patch.object(pre,"lark_json",side_effect=preview):
            self.assertTrue(pre.consume_preview())
            self.assertTrue(pre.reply_preview())
        with patch.object(pre,"lark_json",return_value={"ok":True,"identity":"bot","dry_run":False,
                                                        "data":{"api":[{"method":"POST"}]}}):
            self.assertFalse(pre.reply_preview())
        with patch.object(pre,"lark_json",return_value={"ok":True,"identity":"bot","data":{"activate_status":1}}):
            self.assertFalse(pre.bot_online())
        with patch.object(pre,"lark_json",return_value={"ok":True,"identity":"bot","data":{"activate_status":2}}):
            self.assertTrue(pre.bot_online())

    def test_timeout_missing_data_config_and_output_are_independent_and_sanitized(self):
        private = "private-content-not-for-output"
        with patch.dict(os.environ,{"ERP_URL":"","ERP_FEISHU_ALLOWED_OPEN_IDS":private}), \
                patch.object(pre,"bot_online",side_effect=subprocess.TimeoutExpired(private,1)), \
                patch.object(pre,"lark_json",return_value={"ok":True}), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            code=erp_cli.main(["bot-check"])
        self.assertEqual(code,1)
        report=json.loads(output.getvalue())
        self.assertFalse(report["preflight_passed"])
        self.assertEqual(report["checks"]["bot_online_enabled"],"timeout")
        for key in ("event_schema","reply_idempotency_dry_run","consume_dry_run","open_id_allowlist"):
            self.assertEqual(report["checks"][key],"fail")
        self.assertEqual(report["checks"]["erp_viewer_http_read"],"missing_configuration")
        self.assertNotIn(private,output.getvalue())
        self.assertEqual(report["daily_report_webhook"],"separate_worker")


if __name__ == "__main__":
    unittest.main()
