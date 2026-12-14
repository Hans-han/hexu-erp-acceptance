"""Synthetic ad ledgers only. Preflights must not create spend or reopen periods."""
import datetime as dt
import sqlite3
import unittest

import ads
import finance_control as control
import qianchuan_import
import reconciliation
import server


class ClosePreflightTests(unittest.TestCase):
    def setUp(self):
        self.db = db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(server.AUTH_SCHEMA)
        server.initialize_audit(db)
        for module in server.MODULES.values():
            module.init(db)
        control.init(db)
        reconciliation.init(db)
        db.execute("INSERT INTO erp_users VALUES(1,'主管','','admin')")
        self.admin = dict(id=1, role='admin', name='主管')

    def account(self, key, start, client='客户甲', product='巨量千川'):
        ads.account(self.db, dict(account_id=key, client=client, product=product, wallet_id='W', start_date=start))

    def spend(self, key, day, amount=0):
        ads.spend_row(self.db, dict(account_id=key, date=day, spend=amount,eligible=amount))

    def read(self, role='finance', **params):
        return control.api(self.db, 'GET', params, dict(role=role), server.MODULES)

    def close(self, day, **extra):
        return control.api(self.db, 'POST', dict(action='close', through=day, reason='试点核对', **extra),
                           self.admin, server.MODULES)

    def test_first_close_counts_calendar_days_per_account_including_leap_day(self):
        self.account('102', '2024-02-26')
        self.account('101', '2024-02-23')
        self.account('103', '2024-03-01')
        self.account('104', '2024-02-28', '客户乙', '方舟')
        self.account('105', '2024-02-29', '客户乙')
        self.account('106', '2024-02-28', '客户乙')
        for day in ('23', '24', '26', '28', '29'):
            self.spend('101', '2024-02-' + day)
        self.spend('102', '2024-02-27', 150)
        self.spend('104', '2024-02-28')
        self.spend('105', '2024-02-29')
        self.spend('106', '2024-03-01')
        changes = self.db.total_changes
        p = self.read(through='2024-02-29')['preflight']
        self.assertEqual((p['start'], p['through'], p['account_count'], p['missing_days']),
                         ('2024-02-23', '2024-02-29', 5, 8))
        fields = ('client', 'account_id', 'start', 'missing_days', 'first_missing')
        self.assertEqual({tuple(row[k] for k in fields) for row in p['missing_accounts']}, {
            ('客户甲', '101', '2024-02-23', 2, '2024-02-25'),
            ('客户甲', '102', '2024-02-26', 3, '2024-02-26'),
            ('客户乙', '104', '2024-02-28', 1, '2024-02-29'),
            ('客户乙', '106', '2024-02-28', 2, '2024-02-28'),
        })
        self.assertEqual(self.db.total_changes, changes)
        self.assertEqual(self.read('admin', through='2024-02-29')['preflight'], p)
        self.assertNotIn('preflight', self.read())
        self.assertTrue(self.close('2024-02-29')['ok'])  # gaps warn, existing close API remains compatible

    def test_late_closed_observations_are_separate_and_current_mismatch_still_blocks(self):
        self.account('101', '2024-01-01')
        self.close('2024-02-29')
        self.spend('101', '2024-03-01', 55)
        self.account('102', '2024-03-31')
        qianchuan_import.apply_daily(self.db, [
            dict(advertiser_id='101', day=day, cost_cents=100)
            for day in ('2024-02-29', '2024-03-01', '2024-04-01')])
        end = '2024-03-31'
        before = self.db.total_changes
        p = self.read(through=end)['preflight']
        self.assertEqual((p['start'], p['missing_days']), ('2024-03-01', 31))
        self.assertEqual([r['first_missing'] for r in p['missing_accounts']], ['2024-03-02', end])
        self.assertEqual([r['day'] for r in p['closed_review']], ['2024-02-29'])
        self.assertIsNone(p['closed_review'][0]['ledger_cents'])
        self.assertEqual([r['day'] for r in p['pending_review']], ['2024-03-01'])
        self.assertEqual(p['pending_review'][0]['difference_cents'], 45)
        self.assertEqual(self.db.total_changes, before)
        with self.assertRaisesRegex(ValueError, '千川日耗未复核'):
            self.close(end)
        self.spend('101', '2024-03-01', 100)
        self.assertEqual(self.read(through=end)['preflight']['pending_review'], [])
        self.close(end)
        with self.assertRaisesRegex(sqlite3.IntegrityError, '已关闭'):
            self.spend('101', '2024-02-29', 100)

    def test_zero_observation_with_no_ledger_row_needs_review_and_is_missing(self):
        end = '2024-02-29'
        self.account('101', end)
        qianchuan_import.apply_daily(self.db, [dict(advertiser_id='101', day=end, cost_cents=0)])
        p = self.read(through=end)['preflight']
        self.assertEqual((p['missing_days'], len(p['pending_review'])), (1, 1))
        self.spend('101', end)
        p = self.read(through=end)['preflight']
        self.assertEqual((p['missing_days'], p['pending_review']), (0, []))
        reconciliation.correct(self.db, dict(advertiser_id='101', day=end, cost_cents=10,
                                              reason='复核', _actor='甲', expected_version=0))
        self.spend('101', end, 10)
        self.assertEqual(self.read(through=end)['preflight']['pending_review'][0]['difference_cents'], 0)
        with self.assertRaisesRegex(ValueError, '千川'):
            self.close(end)

    def test_authorization_empty_accounts_and_invalid_or_closed_dates(self):
        with self.assertRaisesRegex(ValueError, '仅财务'):
            self.read('operations', through='2024-02-29')
        for day in ('2024-02-28', 'bad', '9999-12-31', None):
            with self.subTest(day=day), self.assertRaises(ValueError):
                self.read(through=day)
        p = self.read(through='2024-02-29')['preflight']
        self.assertEqual((p['account_count'], p['start'], p['missing_accounts']), (0, None, []))
        self.close('2024-02-29')
        with self.assertRaisesRegex(ValueError, '回退'):
            self.read(through='2024-02-29')

    def test_long_history_uses_bounded_reads(self):
        for key in range(100):
            self.account(str(key + 1), '2000-01-01')
        trace = []
        self.db.set_trace_callback(trace.append)
        p = self.read(through='2024-12-31')['preflight']
        self.db.set_trace_callback(None)
        self.assertEqual(p['missing_days'], 100 * (dt.date(2025, 1, 1) - dt.date(2000, 1, 1)).days)
        self.assertLessEqual(len(trace), 8)

    def test_preflight_hash_rejects_new_account_and_allows_rechecked_gaps(self):
        self.account('101', '2024-02-28')
        self.spend('101', '2024-02-28', 100)
        self.spend('101', '2024-02-29', 100)
        p = self.read(through='2024-02-29')['preflight']
        self.account('102', '2024-02-28')
        with self.assertRaisesRegex(ValueError, '预检后账户或日耗已变化，请重新检查'):
            self.close('2024-02-29', preflight_hash=p['preflight_hash'])
        p2 = self.read(through='2024-02-29')['preflight']
        self.assertNotEqual(p2['preflight_hash'], p['preflight_hash'])
        self.assertGreater(p2['missing_days'], 0)
        self.assertTrue(self.close('2024-02-29', preflight_hash=p2['preflight_hash'])['ok'])

    def test_preflight_hash_invalidated_even_when_spend_reverted(self):
        self.account('101', '2024-02-29')
        self.spend('101', '2024-02-29', 100)
        p = self.read(through='2024-02-29')['preflight']
        self.spend('101', '2024-02-29', 200)
        self.spend('101', '2024-02-29', 100)
        with self.assertRaisesRegex(ValueError, '预检后账户或日耗已变化，请重新检查'):
            self.close('2024-02-29', preflight_hash=p['preflight_hash'])
        p2 = self.read(through='2024-02-29')['preflight']
        self.assertNotEqual(p2['preflight_hash'], p['preflight_hash'])
        self.assertTrue(self.close('2024-02-29', preflight_hash=p2['preflight_hash'])['ok'])

    def test_close_rejects_empty_hash_and_prioritizes_duplicate_close(self):
        self.account('101', '2024-02-29')
        self.spend('101', '2024-02-29', 100)
        for bad in ('', None):
            with self.assertRaisesRegex(ValueError, '预检后账户或日耗已变化，请重新检查'):
                self.close('2024-02-29', preflight_hash=bad)
        p = self.read(through='2024-02-29')['preflight']
        self.assertTrue(self.close('2024-02-29', preflight_hash=p['preflight_hash'])['ok'])
        self.db.execute("INSERT INTO fin_requests(path,payload,digest,maker) VALUES('/api/test','{}','next',1)")
        with self.assertRaisesRegex(ValueError, '不能重复关账或回退关账日期'):
            self.close('2024-02-29', preflight_hash=None)
        with self.assertRaisesRegex(ValueError, '不能重复关账或回退关账日期'):
            self.close('2024-01-31', preflight_hash=p['preflight_hash'])

    def test_out_of_range_changes_do_not_invalidate_preflight_hash(self):
        self.account('101', '2024-02-29')
        self.spend('101', '2024-02-29', 100)
        p = self.read(through='2024-02-29')['preflight']
        self.account('102', '2024-03-01')
        self.spend('101', '2024-03-01', 50)
        self.spend('102', '2024-03-01', 80)
        self.spend('101', '2024-03-01', 90)
        p2 = self.read(through='2024-02-29')['preflight']
        self.assertEqual(p2['preflight_hash'], p['preflight_hash'])
        self.assertTrue(self.close('2024-02-29', preflight_hash=p['preflight_hash'])['ok'])
