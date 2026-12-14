import sqlite3
import unittest
import finance_control as fc
import server


class FinanceControlTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(server.AUTH_SCHEMA)
        server.initialize_audit(db)
        for module in server.MODULES.values():
            module.init(db)
        fc.init(db)
        self.admin = dict(id=1,name='主管',role='admin')
        self.maker = dict(id=2,name='经办',role='finance')
        db.execute("INSERT INTO erp_users VALUES(1,'主管','','admin'),(2,'经办','','viewer')")
        db.execute("INSERT INTO erp_job_roles VALUES(2,'finance')")
        db.execute("INSERT INTO ad_clients(client) VALUES('甲')")
        self.cash = dict(client='甲',amount=30000,ref='XYZ',received_on='2025-12-31')
        self.path = '/api/ads/deposits'

    def act(self,action,who=None,**fields):
        return fc.api(self.db,'POST',dict(action=action,reason='核对原单',**fields),who or self.admin,server.MODULES)

    def submit(self):
        return fc.submit(self.db,self.path,self.cash,self.maker)['pending_approval']

    def test_dual(self):
        self.assertFalse(fc.requires_review(self.db,self.path,self.cash))
        self.act('enable')
        rid = self.submit()
        self.assertEqual(self.submit(),rid)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM customer_deposits').fetchone()[0],0)
        with self.assertRaisesRegex(ValueError,'自审'):
            self.act('approve',self.maker,id=rid)
        with self.assertRaisesRegex(ValueError,'待审批'):
            self.act('close',through='2025-12-31')
        self.act('approve',id=rid,amount=999)
        self.assertEqual(self.db.execute('SELECT amount FROM customer_deposits').fetchone()[0],30000)
        with self.assertRaisesRegex(ValueError,'已处理'):
            self.act('approve',id=rid)
        self.assertEqual(fc.api(self.db,'GET',{},self.maker,server.MODULES)['history'][0]['checker'],'主管')

    def test_disallow_unreviewed_funds_and_disabled_author(self):
        self.act('enable')
        rid = self.submit()
        self.db.execute('INSERT INTO erp_disabled_users VALUES(2)')
        with self.assertRaisesRegex(ValueError,'已停用'):
            self.act('approve',id=rid)
        self.act('reject',id=rid)
        with self.assertRaisesRegex(sqlite3.IntegrityError,'双人审批'):
            server.ads.api(self.db,'POST','/deposits',self.cash,{})
        self.assertTrue(fc.requires_review(self.db,'/api/jobs/import',dict(kind='payments')))
        with self.assertRaisesRegex(sqlite3.IntegrityError,'双人审批'):
            self.db.execute("INSERT INTO tr_vouchers VALUES ('B','ar','甲','2025-12-31',30000,'test')")

    def test_period_lock(self):
        self.db.execute("INSERT INTO ad_accounts VALUES('A','甲','W','投放','2025-01-01')")
        self.db.execute("INSERT INTO ad_spend VALUES('A','2025-01-01',100,100)")
        with self.assertRaises(ValueError):
            self.act('close',through='2025-12-30')
        with self.assertRaises(ValueError):
            self.act('close',self.maker,through='2025-12-31')
        self.act('close',through='2025-12-31')
        with self.assertRaises(ValueError):
            self.act('close',through='2025-11-30')
        with self.assertRaisesRegex(sqlite3.IntegrityError,'已关闭'):
            self.db.execute("UPDATE ad_spend SET date='2026-01-01'")
        with self.assertRaisesRegex(sqlite3.IntegrityError,'已关闭'):
            self.db.execute("DELETE FROM ad_spend")
        with self.assertRaisesRegex(ValueError,'已关闭'):
            server.jobs.import_rows(self.db,'spend','account_id,date,spend,eligible\nA,2026-01-01,200,200\nA,2025-12-31,300,300\n')
        self.assertEqual(self.db.execute('SELECT SUM(spend) FROM ad_spend').fetchone()[0],100)
        self.db.execute("INSERT INTO ad_spend VALUES('A','2026-01-01',200,200)")
        self.act('enable')
        rid = self.submit()
        with self.assertRaisesRegex(sqlite3.IntegrityError,'已关闭'):
            self.act('approve',id=rid)
        self.assertEqual(self.db.execute('SELECT state FROM fin_requests').fetchone()[0],'pending')
        with self.assertRaisesRegex(sqlite3.IntegrityError,'双人审批'):
            server.ads.api(self.db,'POST','/deposits',dict(self.cash,received_on='2026-01-01'),{})


class FinanceWorkflowHTTP(unittest.TestCase):
    def test_two_sessions_review_and_restart(self):
        import os
        import tempfile
        from unittest.mock import patch
        from test_server import Browser
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "ERP_DEMO":"1","ERP_DB":tmp+"/finance.sqlite3","ERP_ADMIN_USER":"demo"
        }):
            server.initialize()
            admin, maker = Browser(), Browser()
            route = '/api/finance-control'
            self.assertEqual(admin.call('/api/login',dict(demo=True),host='localhost')[0],200)
            status, result = admin.call('/api/jobs/import',dict(kind='payments',text='',review_only=True))
            self.assertEqual(status,409,result)
            self.assertIn('双人审批',result['error'])
            credentials = dict(username='finance-test',password='Local-test-only-123')
            self.assertEqual(admin.call('/api/staff/credentials',dict(operation='create',**credentials))[0],200)
            self.assertEqual(maker.call('/api/login',credentials)[0],200)
            self.assertEqual(maker.call(route)[0],403)
            self.assertEqual(admin.call('/api/staff',dict(role='finance',username='finance-test'))[0],200)
            self.assertEqual(maker.call('/api/login',credentials)[0],200)
            self.assertEqual(admin.call(route,dict(action='enable',reason='test'))[0],200)
            self.assertEqual(admin.call('/api/ads/accounts',dict(account_id='FIN1',client='甲',wallet_id='F1',
                                                         start_date='2025-12-01'))[0],200)
            status, result = maker.call('/api/ads/deposits',dict(client='甲',amount=1000,
                                                               ref='F-DEP1',received_on='2025-12-10'))
            self.assertEqual(status,200,result)
            rid = result['pending_approval']
            review = dict(action='approve',id=rid,reason='checked')
            self.assertEqual(maker.call(route,review)[0],400)
            self.assertEqual(admin.call(route+'?id='+str(rid))[1]['payload']['amount'],1000)
            self.assertEqual(admin.call(route,review)[0],200)
            self.assertEqual(admin.call(route,dict(action='close',through='2025-12-31',reason='checked'))[0],200)
            server.initialize()
            self.assertEqual(admin.call(route)[1]['closed_through'],'2025-12-31')
            status, result = maker.call('/api/ads/spend',dict(account_id='FIN1',date='2025-12-02',spend=123,eligible=123))
            self.assertEqual(status,403,result)
            status, result = admin.call('/api/ads/spend',dict(account_id='FIN1',date='2025-12-02',spend=123,eligible=123))
            self.assertEqual(status,409,result)
