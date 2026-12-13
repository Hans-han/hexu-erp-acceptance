import secrets
import unittest
from contextlib import closing

import ads
import qianchuan_import
import server
import test_center_http


class CorrectDaily(unittest.TestCase):
    def test_live_role_version_actor_and_replay(self):
        t=test_center_http.CenterHTTPTests()
        self.addCleanup(t.doCleanups)
        t.setUp()
        call=t.http.call
        path='/api/reconcile'
        call(path,expected=401)
        t.login()
        day='2026-01-02'
        source=dict(day=day,advertiser_id='101',cost_cents=2500)
        with closing(server.connect()) as db, db:
            ads.account(db,dict(account_id='101',wallet_id='W',client='甲',start_date=day))
            qianchuan_import.apply_daily(db,[source])
        self.assertEqual(call(path)['day'],day)
        edit=dict(source,cost_cents=2000,expected_version=0,reason='核对原始报表',_actor='冒名')
        call(path,edit,use_csrf=False,expected=403)
        receipt=call(path,edit)
        self.assertEqual(receipt['version'],1)
        call(path,edit,expected=409)
        with closing(server.connect()) as db, db:
            qianchuan_import.apply_daily(db,[source])
            self.assertTrue(db.execute("SELECT 1 FROM erp_trace WHERE action='千川日耗 / 更正' AND result='ok'").fetchone())
        row=call(path+'?day='+day)['rows'][0]
        self.assertEqual(receipt['change'],row['history'][0])
        self.assertEqual((row['effective_cents'],row['cost_cents'],row['history'][0]['actor']),(2000,2500,'center-test-admin'))
        pw=secrets.token_urlsafe(30)
        call('/api/staff/credentials',dict(operation='create',username='read-only',password=pw))
        call('/api/logout',{})
        call('/api/login',dict(username='read-only',password=pw))
        call(path,expected=403)
        call(path,dict(edit,expected_version=1,cost_cents=2500),expected=403)
