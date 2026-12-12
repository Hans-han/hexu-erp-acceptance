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
import center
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

    def submit_auth(self,key,action,version,expected=200,**params):
        return self.http.call('/api/center',dict(channel=key,action=action,version=version,
            day=self.state()['today'],config={'channel':key},**params),expected=expected)

    def test_authorizations(self):
        self.login()
        from test_platform_auth import SECRET
        JK = json.dumps({'app_key':'fake','app_secret':'mock-private'})
        for key,secret in [('jackyun_auth',JK),('ocean_mcp',SECRET)]:
            self.submit_auth(key,'save',0,400,secret='{}')
            self.submit_auth(key,'save',0,secret=secret)
            for op in ['preview','schedule','sync']:
                self.submit_auth(key,op,1,400)
            self.submit_auth(key,'test',1)
            with closing(server.connect()) as db, patch('jackyun_center._reader') as reader, patch('platform_auth.discover',return_value={'tools':2}) as mcp:
                reader.return_value.return_value = {'code':200,'result':{'data':{'goodsStockQuantity':[]}}}
                self.assertTrue(center.process_one(db))
                if key=='jackyun_auth':
                    reader.return_value.assert_called_once()
                    self.assertEqual(reader.return_value.call_args.args[1]['pageSize'],1)
                else:
                    mcp.assert_called_once()
                ref=db.execute('SELECT credential FROM platform_config WHERE channel=?',(key,)).fetchone()[0]
                file=center.credential_file(db,ref)
                self.assertEqual(file.stat().st_mode & 0o777,0o600)
            state=self.state()
            self.assertEqual(state['runs'][0]['state'],'success')
            self.assertNotIn('mock-private',json.dumps(state))
            self.submit_auth(key,'clear',1)
            self.assertFalse(file.exists())

    def test_rotation(self):
        JK = json.dumps({"app_key":"fake","app_secret":"mock-private"})
        self.login()
        with closing(server.connect()) as db, db:
            db.execute("""INSERT INTO platform_config(channel,version,config,interval,due)
                          VALUES('stock',1,'{}',60,9999999999)""")
        self.submit_auth('jackyun_auth','save',0,secret=JK)
        stock=next(c for c in self.state()['channels'] if c['channel']=='stock')
        self.assertEqual((stock['interval'],stock['version']),(0,2))
        self.submit_auth('stock','test',2)
        self.submit_auth('jackyun_auth','clear',1,400)
        with closing(server.connect()) as db, patch('jackyun_center.run',return_value={'read':1}) as call:
            center.process_one(db)
            self.assertEqual(json.loads(call.call_args.args[2]),json.loads(JK))
