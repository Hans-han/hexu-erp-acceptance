import contextlib
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from wsgiref.simple_server import make_server, WSGIRequestHandler

import monitor
import server


class Silent(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class MonitorTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "test.db"
        env = patch.dict(os.environ, {"ERP_DB":str(self.path),"ERP_DEMO":"1"})
        env.start()
        self.addCleanup(env.stop)

    def test_local_checks_and_failure_signals(self):
        server.initialize()
        with contextlib.closing(server.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO job_worker VALUES(1,?)",(monitor.notifications.now().isoformat(),))
        http = make_server("127.0.0.1",0,server.application,handler_class=Silent)
        url = f"http://127.0.0.1:{http.server_port}"
        self.addCleanup(http.server_close)
        thread = threading.Thread(target=http.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        self.assertEqual(monitor.probe(self.path,url,1,True)["failed"],[])
        with contextlib.closing(server.connect()) as db:
            db.execute("DELETE FROM job_worker")
            db.execute("INSERT INTO job_feed_failures VALUES('stock','secret','x','y','z')")
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            result = monitor.probe(self.path,url,10**10)
            self.assertEqual(result["failed"], ["disk","feed","worker","write_lock"])
            self.assertNotIn("secret",str(result))
        result = monitor.probe(self.path.with_name("missing.db"),"bad",1)
        self.assertEqual(result["failed"],["database","web"])
        self.assertFalse(self.path.with_name("missing.db").exists())

    def test_alert_dedup_and_recovery(self):
        issue = {"failed":["web"],"time":"2026-01-01"}
        state = self.path.with_name("state.db")
        with patch.dict(os.environ, {"ERP_MONITOR_ENABLED":"1","ERP_MONITOR_SECRET":"test",
                "ERP_MONITOR_WEBHOOK":"https://open.feishu.cn/open-apis/bot/v2/hook/"+"a"*20}), \
                patch.object(monitor.notifications,"send",return_value="已送达") as sender:
            self.assertEqual(monitor.alert(issue,state,300),"未启用")
            os.environ["ERP_DEMO"] = "0"
            self.assertEqual(monitor.alert(issue,state,300),"已送达")
            self.assertEqual(monitor.alert(issue,state,300),"已限频")
            self.assertIn("sign",sender.call_args.args[1])
            self.assertEqual(monitor.alert(dict(issue,failed=[]),state,300),"已送达")
            self.assertEqual(monitor.alert(dict(issue,failed=[]),state,300),"正常")
            self.assertEqual(sender.call_count,2)
