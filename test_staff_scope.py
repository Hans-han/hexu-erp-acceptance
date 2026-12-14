import json
import os
import secrets
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import ads
import qianchuan_import
import server
from qa.accept_http import HTTP


class Assignment(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.token=secrets.token_hex(24)
        self.pw=secrets.token_urlsafe(30)
        env=patch.dict(os.environ, ERP_DB=str(Path(directory.name)/'erp.sqlite3'), ERP_DEMO='0',
                       ERP_ADMIN_USER='test-scope-admin', ERP_ADMIN_PASSWORD=secrets.token_urlsafe(30),
                       ERP_MCP_USERS=json.dumps({'scoped-ops':self.token}))
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        admin,employee=HTTP('pair'),HTTP('pair')
        self.addCleanup(admin.close)
        self.addCleanup(employee.close)
        self.a,self.b=admin.call,employee.call
        self.a('/api/login',dict(username='test-scope-admin',password=os.environ['ERP_ADMIN_PASSWORD']))
        self.login=dict(username='scoped-ops',password=self.pw)
        self.a('/api/staff/credentials',dict(self.login,operation='create'))
        self.day='2026-01-02'
        with closing(server.connect()) as db,db:
            for key,client in [('101','甲'),('102','甲'),('103','乙')]:
                ads.account(db,dict(client=client,account_id=key,wallet_id='shared',start_date=self.day))
                qianchuan_import.apply_daily(db,[dict(advertiser_id=key,day=self.day,cost_cents=100)])
            qianchuan_import.apply_daily(db,[dict(advertiser_id='103',day='2026-01-04',cost_cents=110)])
            db.execute("INSERT INTO ad_spend VALUES('101',?,0,0)",(self.day,))
        self.scope='/api/staff/ad-scope'
        self.request=dict(username='scoped-ops',expected_version=0,reason='分配客户',restricted=True,
                          grants=[dict(client='甲',accounts=['101'])])

    def test_operations_read_write_mcp_and_revoke(self):
        self.a('/api/staff',dict(username='scoped-ops',role='operations'))
        self.b('/api/login',self.login)
        self.a(self.scope,self.request)
        self.b('/api/dashboard',expected=401)
        self.assertTrue(self.b('/api/login',self.login)['ad_scoped'])
        self.assertTrue(self.b('/api/session')['ad_scoped'])
        for path in ('/api/ads/accounts','/api/ads/advances','/api/ads/profits','/api/dashboard',
                     '/api/agency-overview','/api/credit','/api/agency-statements','/api/rebate-source',
                     '/api/staff','/api/staff/ad-scope','/api/jobs/reports/1/download','/api/assistant',
                     '/api/trade/overview','/api/finance-control','/api/center','/api/portal'):
            self.b(path,expected=403)
        for path in ('/api/ads/spend','/api/reconcile/post-review','/api/ads/profit-preview',
                     '/api/assistant','/api/jobs/import','/api/staff/ad-scope'):
            self.b(path,{},expected=403)
        self.b('/mcp',dict(method='tools/list',jsonrpc='2.0',id=1),bearer=self.token,expected=403)
        rows=self.b('/api/my-ads?day='+self.day+'&client=%E4%B9%99')['rows']
        self.assertEqual([(r['account_id'],r['month_cents'],r['missing_days']) for r in rows],[('101',0,0)])
        self.assertNotIn('wallet_id',rows[0])
        self.assertIsNone(self.b('/api/my-ads?day=2026-01-03')['rows'][0]['daily_cents'])
        edit=dict(advertiser_id='103',day=self.day,expected_version=0,reason='其他客户',cost_cents=150)
        self.a('/api/reconcile',edit)
        d=self.b('/api/reconcile')
        self.assertEqual(d['day'],self.day)
        self.assertFalse(d['can_post'])
        self.assertEqual([r['advertiser_id'] for r in d['rows']],['101'])
        self.b('/api/reconcile',edit,expected=403)
        self.b('/api/reconcile',dict(edit,advertiser_id='102'),expected=403)
        self.b('/api/reconcile',dict(edit,advertiser_id='101',reason='复查'))
        self.a(self.scope,dict(self.request,grants=[],expected_version=1))
        self.b('/api/my-ads',expected=401)
        self.b('/api/login',self.login)
        self.assertEqual(self.b('/api/my-ads')['rows'],[])
        self.assertEqual(self.b('/api/reconcile')['rows'],[])
        self.b('/api/logout',{})

    def test_viewer_full_client_role_change_history_restore(self):
        self.a(self.scope,dict(self.request,grants=[dict(client='甲',accounts=[])]))
        with closing(server.connect()) as db,db:
            ads.account(db,dict(client='甲',account_id='104',wallet_id='shared',start_date=self.day))
        self.b('/api/login',self.login)
        self.assertEqual([r['account_id'] for r in self.b('/api/my-ads?day='+self.day)['rows']],['101','102','104'])
        self.b('/api/reconcile',expected=403)
        self.b('/api/reconcile',{},expected=403)
        self.a('/api/staff',dict(username='scoped-ops',role='finance'))
        self.assertTrue(self.b('/api/login',self.login)['ad_scoped'])
        self.b('/api/credit',expected=403)
        self.b('/api/agency-statements',expected=403)
        self.a(self.scope,dict(self.request,grants=[],expected_version=1,restricted=False))
        self.b('/api/credit',expected=401)
        self.assertFalse(self.b('/api/login',self.login)['ad_scoped'])
        self.b('/api/credit')
        changes=self.a(self.scope)['users'][0]['history']
        self.assertEqual([h['version'] for h in changes],[2,1])
        self.assertEqual(changes[1]['grants'],[dict(client='甲',accounts=[])])

    def test_new_scoped_account_starts_with_no_customers(self):
        login=dict(self.login,username='new-operator')
        self.a('/api/staff/credentials',dict(login,operation='create',kind='ad_scoped'))
        self.assertTrue(self.b('/api/login',login)['ad_scoped'])
        self.assertEqual(self.b('/api/my-ads')['rows'],[])
        self.b('/api/dashboard',expected=403)
        self.assertTrue(next(r for r in self.a('/api/staff')['rows'] if r['name']=='new-operator')['ad_scoped'])

    def test_reject_invalid_assignments_and_conflict(self):
        self.a(self.scope,self.request,use_csrf=False,expected=403)
        for change in [dict(username='test-scope-admin'),dict(grants=[dict(client='甲',accounts=['103'])]),
                       dict(reason=' '),dict(restricted='false'),dict(grants=[dict(client='甲')]),
                       dict(grants=self.request['grants']*2)]:
            self.a(self.scope,dict(self.request,**change),expected=400)
        self.a(self.scope,self.request)
        self.a(self.scope,self.request,expected=409)
        self.assertEqual(self.a(self.scope)['users'][0]['version'],1)
