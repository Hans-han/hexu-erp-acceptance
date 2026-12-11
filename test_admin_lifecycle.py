"""Host maintenance must preserve an enabled administrator and account for its changes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import server
from test_server import Browser


class AdminLifecycleTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.first_password = secrets.token_urlsafe(24)
        env = patch.dict(os.environ, {"ERP_DB":str(Path(root.name)/"erp.db"),"ERP_DEMO":"0",
            "ERP_ADMIN_USER":"first","ERP_ADMIN_PASSWORD":self.first_password})
        env.start()
        self.addCleanup(env.stop)
        server.initialize()

    def change(self, name, role=None):
        with closing(server.connect()) as db:
            server.maintain_user(db, name, secrets.token_urlsafe(24), role)

    def test_disabled_account_cannot_be_promoted_or_counted_as_admin(self):
        self.change("inactive", "viewer")
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO erp_disabled_users SELECT id FROM erp_users WHERE name='inactive'")
        with self.assertRaisesRegex(ValueError, "先启用"):
            self.change("inactive", "admin")
        # A disabled admin may already exist in a database from a previous release.
        with closing(server.connect()) as db, db:
            db.execute("UPDATE erp_users SET role='admin' WHERE name='inactive'")
        with self.assertRaisesRegex(ValueError, "启用的管理员"):
            self.change("first", "operations")
        b = Browser()
        self.assertEqual(b.call("/api/login", {"username":"first","password":self.first_password})[0],200)
        with closing(server.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM erp_audit WHERE host_uid IS NOT NULL").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM erp_job_roles").fetchone()[0],0)

    def test_two_concurrent_demotions_keep_one_admin(self):
        self.change("second", "admin")
        barrier = threading.Barrier(2)
        def demote(name):
            barrier.wait(timeout=10)
            try:
                self.change(name,"viewer")
            except ValueError as exc:
                self.assertIn("启用的管理员",str(exc))
                return False
            return True
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(demote,["first","second"]), [True,False])
        with closing(server.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM erp_users WHERE role='admin'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM erp_audit WHERE host_uid IS NOT NULL").fetchone()[0],2)

    def test_password_rotation_preserves_job_and_invalidates_session(self):
        pw = secrets.token_urlsafe(24)
        with closing(server.connect()) as db:
            server.maintain_user(db, "clerk", pw, "finance")
        b = Browser()
        self.assertEqual(b.call("/api/login",{"username":"clerk","password":pw})[1]["role"],"finance")
        self.change("clerk")
        self.assertFalse(b.call("/api/session")[1]["authenticated"])
        with closing(server.connect()) as db:
            row = db.execute("SELECT job FROM erp_job_roles JOIN erp_users ON id=user_id WHERE name='clerk'").fetchone()
            self.assertEqual(row["job"],"finance")

    def test_existing_audit_migrates_and_actor_is_host(self):
        with closing(server.connect()) as db, db:
            db.execute("DROP TABLE erp_audit")
            db.execute("""CREATE TABLE erp_audit(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL
                REFERENCES erp_users(id),action TEXT NOT NULL,created_at TEXT NOT NULL)""")
            db.execute("""INSERT INTO erp_audit SELECT 27,id,'早期记录',CURRENT_TIMESTAMP
                FROM erp_users WHERE name='first'""")
        server.initialize()
        self.change("second","admin")
        b = Browser()
        self.assertEqual(b.call("/api/login",{"username":"first","password":self.first_password})[0],200)
        rows=b.call("/api/audit")[1]["rows"]
        self.assertEqual((rows[1]["id"],rows[1]["name"],rows[1]["action"]),(27,"first","早期记录"))
        host_name=f"主机 CLI UID {os.geteuid()}"
        self.assertEqual(rows[0]["name"],host_name)
        self.assertIn("无 → admin",rows[0]["action"])
        self.assertEqual(b.call("/api/audit?"+urlencode({"user":host_name}))[1]["rows"],[rows[0]])
