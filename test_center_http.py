"""Exercise the authorized integration-center workflow through loopback TCP and a fresh production-mode database."""
import datetime as dt
import json
import os
import secrets
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import server
from qa.accept_http import HTTP


class CenterHTTPTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.password = secrets.token_urlsafe(32)
        settings = patch.dict(os.environ, {
            "ERP_DB": str(Path(directory.name) / "erp.sqlite3"),
            "ERP_DEMO": "0",
            "ERP_ADMIN_USER": "center-test-admin",
            "ERP_ADMIN_PASSWORD": self.password,
        })
        settings.start()
        self.addCleanup(settings.stop)
        server.initialize()
        self.http = HTTP("tcp")
        self.addCleanup(self.http.close)
        self.secret = "fake-token-" + secrets.token_hex(12)
        self.config = {"channel": "spend", "agent_id": "120", "account_ids": ["123"],
                       "eligible_field": "cash_cost", "unit": "fen"}

    def login(self):
        self.http.call("/api/login", {"username": "center-test-admin", "password": self.password})

    def state(self):
        return self.http.call("/api/center")

    def spend(self, state):
        return next(row for row in state["channels"] if row["channel"] == "spend")

    def save(self, **request):
        return self.http.call("/api/center", {
            "action": "save", "channel": "spend", "version": 0,
            "config": self.config, "secret": self.secret,
        }, **request)

    def run_worker(self):
        import center
        with patch("ocean_center.run", return_value={"rows": 1}) as provider:
            with closing(server.connect()) as db:
                center.process_one(db)
            provider.assert_called_once()
        self.assertFalse(self.spend(self.state())["busy"])

    def test_admin_saves_without_disclosing_secret_and_rejects_stale_version(self):
        self.login()
        initial = self.state()
        self.assertEqual(initial["runs"], [])
        spend = self.spend(initial)
        self.assertEqual(spend["version"], 0)
        self.assertFalse(spend["has_secret"])
        self.assertFalse(spend["busy"])
        self.save(use_csrf=False, expected=403)
        self.assertEqual(self.spend(self.state())["version"], 0)
        receipt = self.save()
        self.assertEqual(receipt["version"], 1)
        self.save(expected=400)
        saved = self.spend(self.state())
        self.assertEqual(saved["version"], 1)
        self.assertTrue(saved["has_secret"])
        for key in ("agent_id", "account_ids", "eligible_field", "unit"):
            self.assertEqual(saved["config"][key], self.config[key])
        audit = self.http.call("/api/audit")
        exported = self.http.call("/api/trace?export=csv")
        self.assertGreater(exported["count"], 0)
        self.assertIn("center-test-admin", exported["csv"])
        for visible in (receipt, self.state(), self.http.log, audit, exported):
            self.assertNotIn(self.secret, json.dumps(visible))

    def test_viewer_sees_channel_status_and_cannot_read_config_or_write(self):
        self.http.call("/api/center", expected=401)
        self.login()
        self.save()
        viewer_password = secrets.token_urlsafe(32)
        self.http.call("/api/staff/credentials", {
            "operation": "create", "username": "center-test-viewer", "password": viewer_password,
        })
        self.http.call("/api/logout", {})
        viewer = self.http.call("/api/login", {"username": "center-test-viewer", "password": viewer_password})
        self.assertEqual(viewer["role"], "viewer")
        state = self.state()
        self.assertTrue(state["channels"])
        self.assertTrue(all(row["config"] is None for row in state["channels"]))
        self.assertNotIn(self.secret, json.dumps(state))
        self.save(expected=403)
        self.assertEqual(self.spend(self.state())["version"], 1)

    def test_provider_failure_is_redacted_and_does_not_authorize_sync(self):
        import center
        self.login()
        self.save()
        day = (dt.date.fromisoformat(self.state()["today"]) - dt.timedelta(days=1)).isoformat()
        operation = {"channel": "spend", "version": 1, "day": day}
        receipt = self.http.call("/api/center", dict(operation, action="preview"))
        with patch("ocean_center.run", side_effect=ValueError("upstream rejected " + self.secret)):
            with closing(server.connect()) as db:
                center.process_one(db)
        state = self.state()
        self.assertFalse(self.spend(state)["busy"])
        self.assertIn(receipt["id"], [run["id"] for run in state["runs"]])
        self.http.call("/api/center", dict(operation, action="sync"), expected=400)
        for visible in (state, self.http.call("/api/trace?export=csv"), self.http.log):
            self.assertNotIn(self.secret, json.dumps(visible))

    def test_worker_requires_same_version_and_day_preview_then_runs_sync_once(self):
        self.login()
        self.save()
        today = dt.date.fromisoformat(self.state()["today"])
        day = (today - dt.timedelta(days=1)).isoformat()
        other_day = (today - dt.timedelta(days=2)).isoformat()
        def enqueue(action, when=day, version=1, expected=200):
            return self.http.call("/api/center", {"channel": "spend", "action": action,
                                  "version": version, "day": when}, expected=expected)

        enqueue("sync", expected=400)
        enqueue("test", version=0, expected=400)
        run_ids = []
        for action in ("test", "preview", "sync"):
            if action == "sync":
                enqueue("sync", when=other_day, expected=400)
            run_ids.append(enqueue(action)["id"])
            self.assertTrue(self.spend(self.state())["busy"])
            enqueue(action, expected=400)
            self.run_worker()
        self.assertEqual(len(set(run_ids)), 3)
        state = self.state()
        self.assertEqual({run["id"] for run in state["runs"]}, set(run_ids))
        for visible in (state, self.http.call("/api/trace?export=csv"), self.http.log):
            self.assertNotIn(self.secret, json.dumps(visible))


if __name__ == "__main__":
    unittest.main()

    def test_schedule_worker_and_retirement(self):
        self.login()
        self.save()
        data=dict(version=1,channel='spend',interval=15,action='schedule')
        self.http.call('/api/center',data,expected=400)
        self.http.call('/api/center',dict(data,action='preview',day=(dt.date.fromisoformat(self.state()['today'])-dt.timedelta(days=1)).isoformat()))
        self.run_worker()
        self.http.call('/api/center',data)
        with closing(server.connect()) as db,db:
            db.execute('UPDATE platform_config SET due=0')
        self.run_worker()
        self.assertEqual(self.state()['runs'][0]['actor'],'定时采集')
        self.assertEqual(next(x for x in self.http.call('/api/integrations')['sources'] if x['provider']=='spend')['state'],'success')
        self.http.call('/api/center',dict(data,action='clear'))
        self.assertFalse(self.spend(self.state())['configured'])
        self.assertFalse(list(Path(str(server.dbpath())+'.credentials').iterdir()))
