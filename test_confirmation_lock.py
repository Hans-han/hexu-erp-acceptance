"""Settlement receipts must be explicit, versioned and rollback-safe."""
import sqlite3
import unittest

import ads
import finance_control as fc
import server


class SettlementRevisionTests(unittest.TestCase):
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
        self.admin = dict(id=1, name='主管', role='admin')
        self.maker = dict(id=2, name='经办', role='finance')
        db.execute("INSERT INTO erp_users VALUES(1,'主管','','admin'),(2,'经办','','viewer')")
        db.execute("INSERT INTO erp_job_roles VALUES(2,'finance')")
        ads.account(db, dict(account_id='A',client='甲',wallet_id='W',start_date='2025-11-01'))
        ads.add_policy(db, dict(policy_id='P',client='甲',product='*',name='返点',mode='flat',
                                start_date='2025-11-01',end_date='2025-12-31',tiers=[dict(min=0,bps=100)]))
        self.base = dict(policy_id='P',month='2025-11',amount=110000,_actor='经办')

    def actual(self):
        return ads.rebates(self.db,ads.asday('2025-11-30'))['rows'][0]

    def post(self, **changes):
        return ads.confirm_rebate(self.db,dict(self.base,**changes))

    def act(self, action, **values):
        return fc.api(self.db,'POST',dict(action=action,reason='复核',**values),self.admin,server.MODULES)

    def test_revision_aba_and_retries(self):
        self.assertEqual(self.actual()['confirmation_version'],0)
        self.assertEqual(self.post()['version'],1)
        self.assertTrue(self.post(expected_version=0)['duplicate'])
        for bad in ({},dict(expected_version=0),dict(expected_version=1,reason=' '),
                    dict(expected_version=True,reason='错误')):
            with self.assertRaises(ValueError):
                self.post(amount=112000,**bad)
        self.post(amount=112000,expected_version=1,reason='补差')
        self.post(amount=110000,expected_version=2,reason='冲回')
        with self.assertRaisesRegex(ValueError,'版本已变化'):
            self.post(amount=109000,expected_version=1,reason='旧页面')
        row = self.actual()
        self.assertEqual(row['actual'],110000)
        self.assertEqual([(r['version'],r['amount'],r['reason'],r['actor']) for r in row['confirmation_history']],
                         [(3,110000,'冲回','经办'),(2,112000,'补差','经办'),(1,110000,'首次登记','经办')])

    def test_approval_checks_version_at_posting(self):
        self.post()
        self.act('enable')
        def submit(amount):
            return fc.submit(self.db,'/api/ads/confirmations',
                             dict(self.base,amount=amount,expected_version=1,reason='更正',_actor='冒名'),
                             self.maker)['pending_approval']
        first,second = submit(112000),submit(113000)
        with self.assertRaisesRegex(sqlite3.IntegrityError,'双人审批'):
            self.post(amount=112000,expected_version=1,reason='跳过审批')
        self.act('approve',id=first)
        with self.assertRaisesRegex(ValueError,'版本已变化'):
            self.act('approve',id=second)
        self.act('reject',id=second)
        row = self.actual()
        self.assertEqual(row['actual'],112000)
        self.assertEqual(row['confirmation_history'][0]['actor'],'经办')
        self.assertEqual(row['confirmation_version'],2)

    def test_legacy_and_closed_period(self):
        self.db.execute("INSERT INTO ad_confirmations VALUES('P','2025-11',0)")
        ads.init(self.db)
        ads.init(self.db)
        self.assertEqual(len(self.actual()['confirmation_history']),1)
        self.post(expected_version=1,reason='原结算单')
        self.act('close',through='2025-11-30')
        with self.assertRaisesRegex(sqlite3.IntegrityError,'关闭'):
            self.post(amount=1,expected_version=2,reason='晚到数据')
        self.assertEqual(self.actual()['confirmation_version'],2)

    def test_rollback_when_history_cannot_be_written(self):
        self.post()
        self.db.execute("""CREATE TRIGGER fail_receipt BEFORE INSERT ON ad_confirmation_history
            WHEN NEW.revision>1 BEGIN SELECT RAISE(ABORT,'写入失败'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError,'失败'):
            self.post(amount=112000,expected_version=1,reason='补差')
        self.assertEqual(self.actual()['actual'],110000)
        self.assertEqual(self.actual()['confirmation_version'],1)
