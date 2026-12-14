"""Private advertising-credit ledgers with synthetic clients and vouchers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
import secrets
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

import ads
import credit
import finance_control as control
import prepayments
import server
from test_server import Browser


class CreditTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(server.AUTH_SCHEMA)
        server.initialize_audit(db)
        for module in server.MODULES.values():
            module.init(db)
        credit.init(db)
        control.init(db)
        db.execute("INSERT INTO erp_users VALUES(1,'主管','','admin'),(2,'财务甲','','editor')")
        db.execute("INSERT INTO erp_job_roles VALUES(2,'finance')")
        self.manager = dict(id=1, name='主管', role='admin')
        self.finance = dict(id=2, name='财务甲', role='finance')
        for account, client in [('A', '甲'), ('B', '甲'), ('C', '乙')]:
            ads.account(db, dict(account_id=account, client=client, start_date='2025-01-01', wallet_id=account))
        self.limit = dict(client='甲', effective_on='2025-01-01', limit_cents=10000,
                          expected_version=0, reason='授信单 1', _actor='伪造')
        self.loan = dict(ref='L1', client='甲', date='2025-01-02', due='2025-01-10',
                         amount=8000, account_id='A', owner='乙经理')

    def save(self, **change):
        return credit.api(self.db, 'POST', dict(self.limit, **change), {}, self.finance)

    def read(self, day='2025-01-31', client='甲'):
        rows = credit.api(self.db, 'GET', {}, dict(date=day), self.manager)['rows']
        return next(row for row in rows if row['client'] == client)

    def advance(self, **change):
        return ads.add_advance(self.db, dict(self.loan, **change))

    def act(self, action, **change):
        return control.api(self.db, 'POST', dict(action=action, reason='凭证核对', **change),
                           self.manager, server.MODULES)

    def test_effective_versions_and_exact_replay(self):
        self.advance()
        self.assertIsNone(self.read()['available_cents'])
        self.assertEqual(self.save()['version'], 1)
        self.assertTrue(self.save()['duplicate'])
        self.save(expected_version=1, effective_on='2025-02-01', limit_cents=5000)
        self.save(expected_version=2, limit_cents=9000)
        self.assertTrue(self.save()['duplicate'])
        with self.assertRaisesRegex(ValueError, '版本已变化'):
            self.save(expected_version=2, limit_cents=20000)
        a, b = self.read(), self.read('2025-02-01')
        self.assertEqual((a['current_version'], a['version'], a['available_cents']), (3, 3, 1000))
        self.assertEqual((b['current_version'], b['available_cents'], b['over_limit_cents']), (2, 0, 3000))
        self.assertEqual([r['actor'] for r in b['history']], ['财务甲'] * 3)
        self.assertTrue(self.advance()['duplicate'])
        with self.assertRaisesRegex(ValueError, '不同记录'):
            self.advance(amount=9000)
        self.advance(ref='LC', client='乙', account_id='C', amount=100000)
        self.assertEqual(self.read(client='乙')['used_cents'], 100000)

    def test_cross_account_limit_repayment_dates_and_overdue(self):
        self.save()
        self.advance()
        ads.repay(self.db, dict(ref='P1', advance_ref='L1', date='2025-01-12', amount=3000))
        with self.assertRaisesRegex(ValueError, '2025-01-11'):
            self.advance(ref='L2', account_id='B', amount=5000, date='2025-01-11', due='2025-01-30')
        self.assertEqual(self.read('2025-01-10')['overdue_cents'], 0)
        self.assertEqual(self.read('2025-01-11')['overdue_cents'], 8000)
        self.advance(ref='L2', account_id='B', amount=5000, date='2025-01-12', due='2025-01-30')
        a = self.read('2025-01-12')
        self.assertEqual((a['used_cents'], a['available_cents'], a['overdue_cents']), (10000, 0, 5000))
        self.assertEqual((a['advances'][0]['owner'], a['advances'][0]['overdue']), ('乙经理', 2))
        with self.assertRaisesRegex(ValueError, '授信额度'):
            self.advance(ref='L3', amount=1, date='2025-01-13', due='2025-01-13')

    def test_backdated_advance_checks_later_debt_and_limit_changes(self):
        self.save()
        self.advance()
        with self.assertRaisesRegex(ValueError, '2025-01-02'):
            self.advance(ref='L0', amount=2001, date='2025-01-01')
        self.save(expected_version=1, effective_on='2025-02-01', limit_cents=0)
        with self.assertRaisesRegex(ValueError, '2025-02-01'):
            self.advance(ref='L0', amount=1)
        self.assertEqual(len(self.read()['advances']), 1)
        self.assertEqual(self.read('2025-02-01')['over_limit_cents'], 8000)

    def test_deposit_application_and_dated_reversal(self):
        self.save()
        self.advance()
        prepayments.register(self.db, dict(client='甲', ref='D', amount=6000, received_on='2025-01-01'))
        self.assertEqual(self.read()['used_cents'], 8000)
        prepayments.apply(self.db, dict(ref='U', deposit_ref='D', target_type='advance', target='L1',
                                        applied_on='2025-01-05', amount=6000))
        prepayments.adjust(self.db, dict(ref='R', deposit_ref='D', kind='reverse', use_ref='U',
                                         day='2025-01-08', reason='冲正', _actor='财务甲'))
        self.assertEqual(self.read('2025-01-05')['used_cents'], 2000)
        self.assertEqual(self.read('2025-01-08')['used_cents'], 8000)
        with self.assertRaisesRegex(ValueError, '2025-01-08'):
            self.advance(ref='L2', amount=5000, date='2025-01-06')

    def test_validation_and_period_close(self):
        for args in (dict(limit_cents=-1), dict(limit_cents=True), dict(expected_version=None),
                     dict(client='无映射'), dict(reason=' '), dict(effective_on='2025-02-29')):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.save(**args)
        with self.assertRaisesRegex(ValueError, '仅管理员'):
            credit.api(self.db, 'GET', {}, {}, dict(role='editor'))
        self.save()
        self.act('close', through='2025-01-31')
        with self.assertRaisesRegex(sqlite3.IntegrityError, '已关闭'):
            self.save(expected_version=1, limit_cents=0)
        with self.assertRaisesRegex(sqlite3.IntegrityError, '已关闭'):
            self.advance()
        self.save(expected_version=1, effective_on='2025-02-01', limit_cents=0)
        self.assertEqual(self.read()['limit_cents'], 10000)

    def test_dual_review_rechecks_versions_and_available_credit_at_posting(self):
        self.act('enable')
        def submit(path, data):
            return control.submit(self.db, path, data, self.finance)['pending_approval']
        with self.assertRaisesRegex(sqlite3.IntegrityError, '双人审批'):
            self.save()
        first = submit('/api/credit', self.limit)
        self.assertEqual(submit('/api/credit', self.limit), first)
        stale = submit('/api/credit', dict(self.limit, limit_cents=20000))
        self.assertEqual(self.read()['version'], 0)
        self.act('approve', id=first)
        self.assertEqual(self.read()['history'][0]['actor'], '财务甲')
        with self.assertRaisesRegex(ValueError, '版本已变化'):
            self.act('approve', id=stale)
        self.act('reject', id=stale)
        loan1 = submit('/api/ads/advances', self.loan)
        loan2 = submit('/api/ads/advances', dict(self.loan, ref='L2'))
        self.act('approve', id=loan1)
        with self.assertRaisesRegex(ValueError, '授信额度'):
            self.act('approve', id=loan2)
        self.assertEqual(self.read()['used_cents'], 8000)
        self.assertEqual(self.db.execute('SELECT state FROM fin_requests WHERE id=?', (loan2,)).fetchone()[0],
                         'pending')


class ConcurrentCreditTests(unittest.TestCase):
    def test_two_operators_cannot_spend_the_same_available_amount(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = tmp + '/test.sqlite3'
            with closing(sqlite3.connect(path)) as db, db:
                ads.init(db)
                credit.init(db)
                ads.account(db, dict(account_id='A', client='客户', wallet_id='W', start_date='2025-01-01'))
                credit.save(db, dict(client='客户', limit_cents=10000, effective_on='2025-01-01',
                                     expected_version=0, _actor='经办', reason='授信单'))
            barrier = Barrier(2, timeout=10)
            def advance(ref):
                with closing(sqlite3.connect(path)) as db, db:
                    db.row_factory = sqlite3.Row
                    barrier.wait()
                    try:
                        ads.add_advance(db, dict(client='客户', ref=ref, date='2025-01-01',
                                                 due='2025-01-03', amount=6000))
                    except ValueError as exc:
                        self.assertIn('授信额度', str(exc))
                        return False
                    return True
            with ThreadPoolExecutor(max_workers=2) as executor:
                self.assertEqual(sum(executor.map(advance, ('L1', 'L2'))), 1)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*),SUM(amount) FROM ad_advances').fetchone(),
                                 (1, 6000))


class CreditHTTPTests(unittest.TestCase):
    def test_roles_writes_and_demo_read_only(self):
        admin = dict(username='credit-admin', password=secrets.token_urlsafe(24))
        body = dict(client='样例客户', effective_on='2025-01-01', limit_cents=10000,
                    expected_version=0, reason='合同 A', _actor='伪造')
        path = '/api/credit'
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                os.environ, ERP_DB=tmp+'/training.db', ERP_DEMO='0',
                ERP_ADMIN_USER=admin['username'], ERP_ADMIN_PASSWORD=admin['password']):
            server.initialize()
            manager, staff = Browser(), Browser()
            self.assertEqual(staff.call(path)[0], 401)
            self.assertEqual(manager.call('/api/login', admin)[0], 200)
            self.assertEqual(manager.call('/api/ads/accounts', dict(
                account_id='A', client=body['client'], start_date='2025-01-01', wallet_id='W'))[0], 200)
            member = dict(username='credit-staff', password=secrets.token_urlsafe(24))
            self.assertEqual(manager.call('/api/staff/credentials', dict(operation='create', **member))[0], 200)
            self.assertEqual(staff.call('/api/login', member)[0], 200)
            self.assertEqual(staff.call(path)[0], 403)
            self.assertEqual(staff.call(path, body)[0], 403)
            self.assertEqual(manager.call('/api/staff', dict(username=member['username'], role='finance'))[0], 200)
            self.assertEqual(staff.call('/api/login', member)[0], 200)
            self.assertEqual(staff.call(path, body, csrf=False)[0], 403)
            self.assertEqual(staff.call(path, body)[0], 200)
            self.assertEqual(staff.call(path, dict(body, limit_cents=0))[0], 409)
            row = manager.call(path+'?date=2025-01-01')[1]['rows'][0]
            self.assertEqual(row['history'][0]['actor'], member['username'])
            self.assertEqual(row['available_cents'], 10000)
            with patch.dict(os.environ, ERP_DEMO='1', ERP_ADMIN_USER='demo', ERP_DB=tmp+'/demo.db'):
                server.initialize()
                demo = Browser()
                self.assertEqual(demo.call('/api/login', dict(demo=True), host='localhost')[0], 200)
                self.assertEqual(demo.call(path)[0], 200)
                self.assertEqual(demo.call(path, body)[0], 403)
