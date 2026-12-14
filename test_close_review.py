"""Synthetic finance scenarios only. No platform credentials or production database."""
import sqlite3
import unittest

import ads
import finance_control as control
import qianchuan_import
import reconciliation
import server


class CloseReviewTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(server.AUTH_SCHEMA)
        server.initialize_audit(db)
        for module in server.MODULES.values():
            module.init(db)
        control.init(db)
        reconciliation.init(db)
        self.manager = dict(id=1, name='甲', role='admin')
        self.finance = dict(id=2, name='乙', role='finance')
        db.execute("INSERT INTO erp_users VALUES(1,'甲','','admin'),(2,'乙','','viewer')")
        db.execute("INSERT INTO erp_job_roles VALUES(2,'finance')")
        self.day = '2025-11-30'
        ads.account(db, dict(account_id='101', client='客户', wallet_id='W', start_date='2025-01-01'))
        self.source = dict(advertiser_id='101', day=self.day, cost_cents=11000000)
        qianchuan_import.apply_daily(db, [self.source])
        self.payload = dict(self.source, reason='平台对账单 001', expected_version=0,
                            ledger_version=0, eligible_cents=9000000, _actor='乙')

    def act(self, action, **data):
        return control.api(self.db, 'POST', dict(action=action, reason='月底核对', **data),
                           self.manager, server.MODULES)

    def row(self):
        return reconciliation.read(self.db, self.day)['rows'][0]

    def test_close_rejects_missing_and_mismatch_but_ignores_future(self):
        with self.assertRaisesRegex(ValueError, '千川'):
            self.act('close', through=self.day)
        self.assertEqual(self.row()['ledger_version'], 0)
        first = reconciliation.post_review(self.db, self.payload)
        self.assertEqual(first['ledger_version'], 1)
        self.assertIsNone(self.row()['postings'][0]['before_cents'])
        reconciliation.correct(self.db, dict(self.payload, cost_cents=12000000, _actor='甲'))
        request = dict(self.payload, cost_cents=12000000, expected_version=1, ledger_version=1)
        with self.assertRaisesRegex(ValueError, '千川'):
            self.act('close', through=self.day)
        with self.assertRaisesRegex(ValueError, '不能复核自己'):
            reconciliation.post_review(self.db, dict(request, _actor='甲'))
        reconciliation.post_review(self.db, request)
        row = self.row()
        self.assertFalse(row['needs_review'])
        self.assertEqual((row['ledger_cents'], row['eligible_cents'], row['difference_cents']),
                         (12000000, 9000000, 0))
        self.assertEqual(row['cost_cents'], 11000000)
        self.assertEqual(row['postings'][0]['before_cents'], 11000000)
        self.assertEqual(row['postings'][0]['actor'], '乙')
        with self.assertRaisesRegex(ValueError, '版本已变化'):
            reconciliation.post_review(self.db, request)
        qianchuan_import.apply_daily(self.db, [dict(self.source, day='2025-12-01')])
        self.act('close', through=self.day)
        with self.assertRaisesRegex(sqlite3.IntegrityError, '已关闭'):
            reconciliation.post_review(self.db, request)
        with self.assertRaisesRegex(ValueError, '千川'):
            self.act('close', through='2025-12-31')

    def test_ledger_match_cannot_bypass_manual_review(self):
        ads.spend_row(self.db, dict(account_id='101', date=self.day, spend=11000001, eligible=9000000))
        reconciliation.correct(self.db, dict(self.payload, cost_cents=11000001, _actor='甲'))
        self.assertEqual(self.row()['difference_cents'], 0)
        self.assertTrue(self.row()['needs_review'])
        with self.assertRaisesRegex(ValueError, '千川'):
            self.act('close', through=self.day)
        request = dict(self.payload, cost_cents=11000001, expected_version=1, ledger_version=1)
        reconciliation.post_review(self.db, request)
        self.assertFalse(self.row()['needs_review'])
        with self.assertRaisesRegex(ValueError, '无需重复'):
            reconciliation.post_review(self.db, request)
        self.act('close', through=self.day)

    def test_versions_explicit_eligibility_and_rollback(self):
        for change in (dict(ledger_version=False), dict(ledger_version=1), dict(expected_version=1),
                       dict(eligible_cents=None), dict(eligible_cents=11000001), dict(reason=' '),
                       dict(cost_cents=10999999), dict(_actor='')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                reconciliation.post_review(self.db, dict(self.payload, **change))
        self.db.execute('SAVEPOINT test_post')
        reconciliation.post_review(self.db, dict(self.payload, eligible_cents=0))
        self.assertEqual(self.row()['eligible_cents'], 0)
        self.db.execute('ROLLBACK TO test_post')
        self.assertIsNone(self.row()['ledger_cents'])
        self.assertEqual(self.row()['postings'], [])
        self.db.execute('RELEASE test_post')

    def test_dual_checker_must_review_latest_version(self):
        self.act('enable')
        path = control.REVIEW_PATH
        with self.assertRaisesRegex(ValueError, '双人审批'):
            reconciliation.post_review(self.db, self.payload)
        def submit(payload):
            return control.submit(self.db, path, payload, self.finance)['pending_approval']
        rid = submit(self.payload)
        self.assertEqual(submit(self.payload), rid)
        self.assertEqual(self.row()['pending_approval'], rid)
        with self.assertRaisesRegex(ValueError, '已有待审批'):
            submit(dict(self.payload, reason='其他说明'))
        reconciliation.correct(self.db, dict(self.payload, cost_cents=12000000))
        with self.assertRaisesRegex(ValueError, '版本已变化'):
            self.act('approve', id=rid)
        self.assertIsNone(self.row()['ledger_cents'])
        self.act('reject', id=rid)
        rid = submit(dict(self.payload, cost_cents=12000000, expected_version=1))
        self.act('approve', id=rid)
        self.assertIsNone(self.row()['pending_approval'])
        self.assertEqual(self.row()['postings'][0]['actor'], '甲')
        self.act('close', through=self.day)

    def test_read_before_full_review_migration(self):
        self.db.execute("DROP TABLE qianchuan_postings")
        self.db.execute("DROP TABLE qianchuan_corrections")
        self.assertTrue(self.row()['needs_review'])
        self.assertEqual(reconciliation.pending_review(self.db, self.day)[0]['cost_cents'], 11000000)
        self.assertFalse(self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='qianchuan_postings'").fetchone())


class ReviewHTTPTests(unittest.TestCase):
    def test_authenticated_review_and_close(self):
        from contextlib import closing
        import secrets
        import test_center_http

        instance = test_center_http.CenterHTTPTests()
        self.addCleanup(instance.doCleanups)
        instance.setUp()
        instance.login()
        call = instance.http.call
        day = '2025-11-30'
        source = dict(day=day, advertiser_id='101', cost_cents=11000000)
        with closing(server.connect()) as db, db:
            ads.account(db, dict(account_id='101', client='甲', wallet_id='W', start_date=day))
            ads.spend_row(db, dict(account_id='101', date=day, spend=11000000, eligible=9000000))
            qianchuan_import.apply_daily(db, [source])
        edit = dict(source, cost_cents=12000000, reason='复核原始凭证', expected_version=0)
        call('/api/reconcile', edit)
        post = dict(edit, expected_version=1, eligible_cents=10000000, ledger_version=1, _actor='伪造')
        close = dict(action='close', reason='完成对账', through=day)
        call('/api/finance-control', close, expected=400)
        call(control.REVIEW_PATH, post, expected=400)
        login = dict(username='finance-user', password=secrets.token_urlsafe(24))
        call('/api/staff/credentials', dict(operation='create', **login))
        call('/api/logout', {})
        call('/api/login', login)
        call(control.REVIEW_PATH, post, expected=403)
        call('/api/logout', {})
        instance.login()
        call('/api/staff', dict(username=login['username'], role='finance'))
        call('/api/logout', {})
        call('/api/login', login)
        call(control.REVIEW_PATH, post, use_csrf=False, expected=403)
        self.assertTrue(call('/api/reconcile')['can_post'])
        self.assertEqual(call(control.REVIEW_PATH, post)['ledger_version'], 2)
        call(control.REVIEW_PATH, post, expected=409)
        row = call('/api/reconcile')['rows'][0]
        self.assertEqual(row['postings'][0]['actor'], 'finance-user')
        self.assertEqual(row['difference_cents'], 0)
        call('/api/logout', {})
        instance.login()
        call('/api/finance-control', close)
        self.assertEqual(call('/api/finance-control')['closed_through'], day)
