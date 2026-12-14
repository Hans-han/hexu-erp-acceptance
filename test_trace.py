"""Trace acceptance through the WSGI entry point with temporary databases only."""
from contextlib import closing
import csv
import io
import json
import os
import secrets
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

import server
from test_server import Browser


class TraceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ERP_DB=tmp.name+'/erp.sqlite3', ERP_DEMO='1')
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.admin = Browser()
        self.assertEqual(self.admin.call('/api/login',dict(demo=True),host='localhost')[0],200)

    def trace(self, **filters):
        status, body = self.admin.call('/api/trace?'+urlencode(filters))
        self.assertEqual(status,200,body)
        self.assertIn('next_before',body)
        return body

    def create(self, username):
        credentials = dict(username=username,password=secrets.token_urlsafe(24))
        status, result = self.admin.call('/api/staff/credentials',dict(operation='create',**credentials))
        self.assertEqual(status,200,result)
        return credentials

    def test_private_trace_login_logout_denials_conflict_and_redaction(self):
        viewer = Browser()
        credentials = self.create('收银测试')
        invalid = secrets.token_urlsafe(24)
        self.assertEqual(viewer.call('/api/login',dict(credentials,password=invalid))[0],401)
        self.assertEqual(viewer.call('/api/login',credentials)[0],200)
        csrf, cookie = viewer.csrf, viewer.sid
        for path in ('/api/trace','/api/trace?export=csv'):
            self.assertEqual(viewer.call(path)[0],403)
            self.assertEqual(Browser().call(path)[0],401)
        self.assertEqual(viewer.call('/api/ads/spend',dict(spend=123))[0],403)
        self.assertEqual(viewer.call('/api/logout',{})[0],200)
        self.assertEqual(self.admin.call('/api/staff/credentials',dict(operation='create',**credentials))[0],409)

        rows = self.trace(user=credentials['username'])['rows']
        self.assertTrue(rows)
        self.assertTrue(all(r['name']==credentials['username'] for r in rows))
        expected = {'id','name','created_at','action','object','result','details','request_id'}
        self.assertTrue(all(expected<=r.keys() and r['request_id'] for r in rows))
        for action in ('/api/login','/api/logout'):
            self.assertTrue(any(action in r['action'] and r['result']=='ok' for r in rows),rows)
        denied = self.trace(user=credentials['username'],result='rejected')['rows']
        self.assertTrue(any('/api/ads/spend' in r['action'] for r in denied),denied)
        self.assertTrue(all(r['result']=='rejected' for r in denied))
        conflicts = self.trace(user='demo',result='conflict')['rows']
        self.assertTrue(any('/api/staff/credentials' in r['action'] for r in conflicts),conflicts)

        # Check persisted rows as well as the query/export projection.
        with closing(server.connect()) as db:
            raw = repr([tuple(row) for row in db.execute('SELECT * FROM erp_trace')])
            password_hash = db.execute('SELECT password_hash FROM erp_users WHERE name=?',
                                       (credentials['username'],)).fetchone()[0]
        materials = (raw, json.dumps(self.trace()), self.trace(export='csv')['csv'])
        for secret in (credentials['password'],invalid,csrf,cookie.split('=',1)[-1],password_hash):
            self.assertTrue(secret)
            self.assertFalse(any(secret in sample for sample in materials))

    def test_spend_change_correlates_before_after_and_request(self):
        account = dict(account_id='TRACE-QA',wallet_id='TRACE-W',client='追溯客户',start_date='2025-01-01')
        self.assertEqual(self.admin.call('/api/ads/accounts',account)[0],200)
        for version,amount in enumerate((12345,23456)):
            status, result = self.admin.call('/api/ads/spend',dict(account_id='TRACE-QA',
                                    date='2025-01-01',spend=amount,eligible=amount,expected_version=version))
            self.assertEqual(status,200,result)
        rows = self.trace(user='demo',q='spend',result='ok')['rows']
        self.assertTrue(rows)
        self.assertTrue(all('spend' in json.dumps(row) for row in rows))
        changes = [r for r in rows if r['action']=='UPDATE ad_spend']
        self.assertEqual(len(changes),1,rows)
        image = json.loads(changes[0]['details'])
        self.assertEqual(image['before']['spend'],12345)
        self.assertEqual(image['after']['spend'],23456)
        req = changes[0]['request_id']
        related = self.trace(q=req)['rows']
        self.assertTrue(any(r['action']=='/api/ads/spend' for r in related),related)
        self.assertTrue(all(r['request_id']==req for r in related))
        self.assertEqual(self.trace(q='UNMATCHED-SENTINEL-4757')['rows'],[])

    def test_beijing_date_inclusive_at_both_midnights(self):
        times = ['2025-04-30T15:59:59.999Z','2025-04-30T16:00:00.000Z',
                 '2025-05-01T15:59:59.999Z','2025-05-01T16:00:00.000Z']
        for stamp in times:
            with patch('audit_log.now',return_value=stamp):
                self.assertEqual(self.admin.call('/api/staff')[0],200)
        rows = self.trace(user='demo',q='staff',start='2025-05-01',end='2025-05-01')['rows']
        self.assertEqual([r['created_at'] for r in rows],times[2:0:-1])
        self.assertEqual(self.admin.call('/api/trace?start=2025-05-02&end=2025-05-01')[0],400)

    def test_csv_escapes_spreadsheet_formulas_and_records_export(self):
        credentials = self.create('=2+3')
        viewer = Browser()
        self.assertEqual(viewer.call('/api/login',credentials)[0],200)
        previous = self.trace()['rows'][0]['id']
        export = self.trace(user=credentials['username'],export='csv')
        rows = list(csv.reader(io.StringIO(export['csv'])))
        self.assertEqual(len(rows)-1,export['count'])
        self.assertGreater(export['count'],0)
        self.assertTrue(any("'=2+3" in row for row in rows[1:]),rows)
        self.assertFalse(any(cell.startswith('=') for row in rows for cell in row))
        after = self.trace(user='demo')['rows']
        self.assertTrue(any(r['id']>previous and 'trace' in r['action'] for r in after),after)

    def test_page_cursor_stays_stable_across_concurrent_new_read(self):
        for _ in range(102):
            self.assertEqual(self.admin.call('/api/staff')[0],200)
        page = self.trace(user='demo',q='staff',result='ok')
        self.assertEqual(len(page['rows']),100)
        self.assertIsNotNone(page['next_before'])
        self.assertEqual(self.admin.call('/api/staff')[0],200)
        rest = self.trace(user='demo',q='staff',result='ok',before=page['next_before'])
        ids = [r['id'] for r in page['rows']+rest['rows']]
        self.assertEqual(len(ids),102)
        self.assertEqual(ids,sorted(set(ids),reverse=True))
        self.assertIsNone(rest['next_before'])

    def test_append_only_and_rollback_has_no_phantom_change(self):
        with closing(server.connect()) as db:
            original = db.execute('SELECT COUNT(*) FROM erp_trace').fetchone()[0]
            self.assertGreater(original,0)
            for sql in ("UPDATE erp_trace SET result='error'", "DELETE FROM erp_trace"):
                with self.assertRaises(sqlite3.IntegrityError), db:
                    db.execute(sql)
            with self.assertRaises(RuntimeError), db:
                db.execute("INSERT INTO ad_clients(client) VALUES('追溯客户')")
                db.execute("INSERT INTO ad_accounts VALUES('TRACE-ROLLBACK','追溯客户','QA','巨量','2025-01-01')")
                self.assertEqual(db.execute('SELECT COUNT(*) FROM erp_trace').fetchone()[0],original+1)
                raise RuntimeError('模拟业务回滚')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM erp_trace').fetchone()[0],original)
        self.assertEqual(self.trace(q='TRACE-ROLLBACK')['rows'],[])
