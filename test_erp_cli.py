"""Exercise the CLI as a subprocess against an isolated ERP listening on TCP."""
import contextlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import erp_cli
from qa.accept_http import HTTP
import server
import trade


class CLIIntegration(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        env = patch.dict(os.environ, {"ERP_DEMO": "1", "ERP_DB": str(self.root / "erp.db"),
                                     "ERP_IMPORT_TOKEN": secrets.token_urlsafe(32),
                                     "ERP_IMPORT_KINDS": "orders", "ERP_SECURE_COOKIE": "0"})
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        service = HTTP("tcp")
        self.addCleanup(service.close)
        self.url = f"http://127.0.0.1:{service.srv.server_port}"

    def command(self, *args, raw=None, success=True, **env):
        cmd = [sys.executable, str(Path(erp_cli.__file__)), "--url", self.url, *args]
        p = subprocess.run(cmd, input=raw, text=True, capture_output=True, timeout=15,
                           env={**os.environ, **env})
        if success:
            self.assertEqual(p.returncode, 0, p.stderr)
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(p.stdout)
        return p.stderr

    def test_machine_upload_then_workbench_reads_and_replay(self):
        self.assertEqual(self.command("health"), {"status":"ok"})
        order = dict(source_id="CLI-TCP-1", order_no="CLI-ORDER", line_no="1", group_code="GR-001",
                     sku="TEA-001", ordered_on=trade.today().isoformat(), qty=3, status="已发货")
        payload = json.dumps({"kind":"orders","rows":[order]},ensure_ascii=False)
        first = self.command("import", "-", raw=payload)
        self.assertFalse(first["duplicate"])
        self.assertEqual(first["count"], 1)
        path = self.root / "upload.json"
        path.write_text(payload, encoding="utf-8")
        replay = self.command("import", str(path))
        self.assertTrue(replay["duplicate"])
        self.assertEqual(first["id"], replay["id"])
        orders = self.command("--demo", "orders", "--order-no", order["order_no"], "--limit", "1")
        self.assertEqual([(r["source_id"],r["qty"]) for r in orders["rows"]], [("CLI-TCP-1",3)])
        self.assertIsNone(orders["next_offset"])
        stocks = self.command("--demo", "stock", "--sku", "TEA-001")
        self.assertEqual({r["sku"] for r in stocks["rows"]}, {"TEA-001"})
        self.assertIn("available", stocks["rows"][0])
        with contextlib.closing(server.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM erp_sessions").fetchone()[0], 0)

    def test_product_create_and_read_and_role_check(self):
        sku = "CLI-MATERIAL"
        result = self.command("--demo", "product-add", "--sku", sku, "--name", "可更改品名", "--brand", "试点品牌")
        self.assertEqual(result["sku"], sku)
        product = self.command("--demo", "product-get", "--sku", sku)["product"]
        self.assertEqual((product["name"],product["brand"],product["revision"]), ("可更改品名","试点品牌",0))
        password = secrets.token_urlsafe(24)
        with contextlib.closing(server.connect()) as db, db:
            db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                       ("readonly",server.hash_password(password)))
        result = self.command("--user", "readonly", "product-get", "--sku", sku, ERP_CLI_PASSWORD=password)
        self.assertEqual(result["product"], product)
        message = self.command("--user", "readonly", "product-add", "--sku", sku+"-2", "--name", "越权测试",
                               ERP_CLI_PASSWORD=password, success=False)
        self.assertIn("HTTP 403", message)

    def test_rejected_token_and_invalid_input(self):
        message = self.command("import", "-", raw='{"kind":"orders","rows":[]}',
                               ERP_IMPORT_TOKEN=secrets.token_urlsafe(32), success=False)
        self.assertIn("HTTP 401", message)
        self.assertIn("UTF-8 JSON", self.command("import", "-", raw="{", success=False))
        self.assertIn("HTTP 400", self.command("--demo","orders","--limit","201",success=False))

    def test_bot_starts_through_dedicated_configuration(self):
        with patch("feishu_bot.main", return_value=7) as run_bot:
            self.assertEqual(erp_cli.main(["bot"]), 7)
        run_bot.assert_called_once_with([])
        message = self.command("--demo", "bot", success=False)
        self.assertIn("独立授权", message)

    def test_refuses_insecure_or_ambiguous_base(self):
        for url in ("http://erp.example.org", "https://user@erp.example.org", "https://erp.example.org/sub",
                    "https://erp.example.org?query=1", "https://erp.example.org/#part"):
            with self.subTest(url=url), self.assertRaises(erp_cli.ClientError):
                erp_cli.Client(url)


if __name__ == "__main__":
    unittest.main()
