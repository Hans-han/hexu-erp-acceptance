import re
import sqlite3
import unittest

import rebate_contracts as rc

PROD = '巨量千川'
ISO_BJ = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00$')


def mk_db():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    rc.init(db)
    return db


def mk_who(db, role, name):
    return db.execute('SELECT ? AS role, ? AS name', (role, name)).fetchone()


def mk_feed(days):
    return {'days': {d: [{'customer': c, 'company_id': co, 'advertiser_id': a, 'mismatch': m}
                         for c, co, a, m in rows] for d, rows in days.items()}}


def post(db, data, who, feed):
    db.execute('BEGIN IMMEDIATE')
    try:
        res = rc.api(db, 'POST', data, who, feed)
        db.commit()
        return res
    except Exception:
        db.rollback()
        raise


class TestRebateContracts(unittest.TestCase):
    def setUp(self):
        self.db = mk_db()
        self.addCleanup(self.db.close)
        self.fin = mk_who(self.db, 'finance', 'fin_chen')
        self.adm = mk_who(self.db, 'admin', 'adm_zhao')
        self.feed = mk_feed({
            '2026-01-01': [('星河电商', 'comp_alpha', '1001', False), ('星河电商', 'comp_alpha', '1002', False)],
            '2026-01-10': [('星河电商', 'comp_alpha', '1001', False), ('青云服饰', 'comp_beta', '2001', False)],
            '2026-01-11': [('星河电商', 'comp_alpha', '1001', False)],
        })

    def test_auth_and_audit_lifecycle(self):
        bad_who = mk_who(self.db, 'viewer', 'fake_auditor')
        with self.assertRaises(ValueError):
            post(self.db, {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '',
                           'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 350, 'reference': 'HT-001'}, bad_who, self.feed)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM ad_rebate_contracts').fetchone()[0], 0)
        r1 = post(self.db, {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '1001',
                            'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 350, 'reference': 'HT-001'}, self.fin, self.feed)
        r2 = post(self.db, {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '1002',
                            'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 500, 'reference': 'HT-002'}, self.adm, self.feed)
        self.assertEqual([x['id'] for x in r2['rows']], [2, 1])
        self.assertNotIn('days', r2)
        self.assertEqual((r1['rows'][0]['created_by'], r1['rows'][0]['void_by']), ('fin_chen', ''))
        self.assertRegex(r1['rows'][0]['created_at'], ISO_BJ)
        with self.assertRaises(ValueError):
            post(self.db, {'action': 'void', 'id': 1, 'reason': '越权作废'}, bad_who, self.feed)
        self.assertEqual(self.db.execute('SELECT void_by FROM ad_rebate_contracts WHERE id=1').fetchone()[0], '')
        v = post(self.db, {'action': 'void', 'id': 1, 'reason': '条款变更'}, self.adm, self.feed)
        voided = [x for x in v['rows'] if x['id'] == 1][0]
        self.assertEqual((voided['void_by'], voided['void_reason']), ('adm_zhao', '条款变更'))
        self.assertRegex(voided['void_at'], ISO_BJ)
        with self.assertRaises(ValueError):
            post(self.db, {'action': 'void', 'id': 1, 'reason': '重复作废'}, self.adm, self.feed)

    def test_strict_rate_dates_and_inputs(self):
        base = {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '1001',
                'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 0, 'reference': 'HT-000'}
        for bad in [{'customer_bps': False}, {'customer_bps': True}, {'company_id':'comp_forged'}, {'_bad':True}, {'customer_bps': 12.5}, {'customer_bps': -1}, {'customer_bps': 10001},
                    {'customer_bps': '100'}, {'start_date': '2026-01-11', 'end_date': '2026-01-10'},
                    {'start_date': '2026-02-30'}, {'account_id': '1001a'}, {'account_id': '1' * 33},
                    {'reference': 'HT\n01'}, {'reference': 'X' * 301}, {'client': ''}, {'product': '其他'}]:
            with self.assertRaises(ValueError):
                post(self.db, {**base, **bad}, self.fin, self.feed)

        self.assertEqual(post(self.db, base, self.fin, self.feed)['rows'][0]['customer_bps'], 0)
        self.assertEqual(post(self.db, {**base, 'account_id': '1002', 'customer_bps': 10000}, self.fin, self.feed)['rows'][0]['customer_bps'], 10000)
        self.assertEqual(rc.resolve(self.db, '星河电商', 'comp_alpha', PROD, {'1001'}, '2026-01-01', '2026-01-10')[:2], (True, 0))

    def test_account_conflicts_and_void_rebuild(self):
        c_all = {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '',
                 'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 300, 'reference': 'HT-ALL'}
        c1 = {**c_all, 'account_id': '1001', 'reference': 'HT-1001'}
        post(self.db, c1, self.fin, self.feed)
        post(self.db, {**c_all, 'account_id': '1002', 'reference': 'HT-1002'}, self.fin, self.feed)
        with self.assertRaises(ValueError):
            post(self.db, c_all, self.fin, self.feed)
        with self.assertRaises(ValueError):
            post(self.db, {**c1, 'start_date': '2026-01-10', 'end_date': '2026-01-11'}, self.fin, self.feed)
        post(self.db, {**c1, 'start_date': '2026-01-11', 'end_date': '2026-01-11'}, self.fin, self.feed)
        post(self.db, {'action': 'void', 'id': 1, 'reason': '重建'}, self.adm, self.feed)
        rebuilt = post(self.db, {**c1, 'customer_bps': 420}, self.fin, self.feed)
        self.assertEqual(rebuilt['rows'][0]['customer_bps'], 420)

    def test_history_switch_and_attribution(self):
        hist_feed = mk_feed({
            '2025-12-31': [('星河电商', 'comp_old', '1001', False)],
            '2026-01-01': [('星河电商', 'comp_alpha', '1001', False)],
            '2026-01-10': [('星河电商', 'comp_alpha', '1001', False)],
            '2026-01-15': [('星河电商', 'comp_new', '1001', False)],
        })
        res = post(self.db, {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '1001',
                             'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 280, 'reference': 'HT-SW'}, self.fin, hist_feed)
        self.assertEqual(res['rows'][0]['company_id'], 'comp_alpha')
        post(self.db, {'action': 'void', 'id': 1, 'reason': '换期'}, self.adm, hist_feed)
        for bad_feed, acct in [
            (mk_feed({'2026-01-05': [('星河电商', 'comp_alpha', '1001', True)]}), '1001'),
            (mk_feed({'2026-01-01': [('星河电商', 'comp_alpha', '1001', False)],
                      '2026-01-05': [('星河电商', 'comp_beta', '1001', False)]}), '1001'),
            (self.feed, '2001'),
            (mk_feed({'2026-01-02': [('星河电商', 'comp_alpha', '1001', False),
                                     ('星河电商', 'comp_other', '1002', False)]}), ''),
            (mk_feed({'2026-01-04': [('星河电商', 'comp_alpha', '1001', False)],
                      '2026-01-05': [('历史客户', 'comp_other', '1001', False)]}), ''),
            (mk_feed({'2026-01-04': [('星河电商', 'comp_alpha', '1001', False)],
                      '2026-01-05': [('历史客户', 'comp_other', '1001', False)]}), '1001'),
        ]:
            with self.assertRaises(ValueError):
                post(self.db, {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': acct,
                               'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 200, 'reference': 'HT-BAD'}, self.fin, bad_feed)
        with self.assertRaises(ValueError):
            post(self.db, {'action': 'create', 'client': '未知客户', 'product': PROD, 'account_id': '',
                           'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 200, 'reference': 'HT-NONE'}, self.fin, self.feed)

    def test_company_wide_contract_safeguards(self):
        data = {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '',
                'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 125,
                'reference': 'HT-WHOLE', '_actor': '伪造人'}
        saved = post(self.db, data, self.fin, self.feed)['rows'][0]
        self.assertEqual(saved['created_by'], 'fin_chen')
        with self.assertRaises(ValueError):
            post(self.db, {**data, 'account_id': '1001'}, self.fin, self.feed)
        match = ('星河电商', 'comp_alpha', PROD, {'1001', '1002'}, '2026-01-01', '2026-01-10')
        self.assertEqual(rc.resolve(self.db, *match)[:2], (True, 125))
        for bad_id in [True, 0, '1', 9999999999999999999999999]:
            with self.assertRaises(ValueError):
                post(self.db, {'action': 'void', 'id': bad_id, 'reason': '测试'}, self.adm, self.feed)
        for role in ['viewer', 'customer', 'editor', 'operations']:
            who = mk_who(self.db, role, '普通员工')
            with self.assertRaises(ValueError):
                rc.api(self.db, 'GET', {'client': data['client'], 'product': PROD}, who, self.feed)
        post(self.db, {'action': 'void', 'id': 1, 'reason': '重建'}, self.adm, self.feed)
        self.assertEqual(rc.resolve(self.db, *match)[:2], (False, None))

    def test_transaction_rollback_and_historical_scope(self):
        future = {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '1001',
                  'start_date': '2026-02-01', 'end_date': '2026-02-28', 'customer_bps': 70, 'reference': 'HT-F'}
        self.db.execute('BEGIN IMMEDIATE')
        rc.api(self.db, 'POST', future, self.fin, self.feed)
        self.db.rollback()
        rc.init(self.db)
        self.assertEqual(rc.api(self.db, 'GET', {'client': future['client'], 'product': PROD}, self.adm)['rows'], [])
        past_switch = mk_feed({'2026-01-01': [('原客户', 'company1', '1001', False)],
                               '2026-01-02': [('星河电商', 'company2', '1001', False)]})
        with self.assertRaises(ValueError):
            post(self.db, future, self.fin, past_switch)
        scoped = self.db.execute("SELECT 'finance' AS role, 'restricted' AS name, 1 AS ad_scoped").fetchone()
        with self.assertRaises(ValueError):
            post(self.db, future, scoped, self.feed)
        row = post(self.db, future, self.fin, self.feed)['rows'][0]
        self.assertEqual(row['company_id'], 'comp_alpha')

    def test_resolve_matching_split_and_privacy(self):
        post(self.db, {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '1001',
                       'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 350, 'reference': 'SECRET-REF-1'}, self.fin, self.feed)
        post(self.db, {'action': 'create', 'client': '星河电商', 'product': PROD, 'account_id': '1002',
                       'start_date': '2026-01-01', 'end_date': '2026-01-10', 'customer_bps': 400, 'reference': 'SECRET-REF-2'}, self.fin, self.feed)
        ok, bps, msg, err = rc.resolve(self.db, '星河电商', 'comp_alpha', PROD, {'1001'}, '2026-01-02', '2026-01-09')
        self.assertEqual((ok, bps, err), (True, 350, None))
        self.assertIn('#1', msg)
        self.assertNotIn('SECRET-REF', msg)
        self.assertNotIn('fin_chen', msg)
        for args in [
            ('星河电商', 'comp_alpha', PROD, {'1001', '1002'}, '2026-01-01', '2026-01-10'),
            ('星河电商', 'comp_alpha', PROD, {'1001'}, '2026-01-01', '2026-01-11'),
            ('星河电商', 'comp_beta', PROD, {'1001'}, '2026-01-01', '2026-01-10'),
            ("星河电商' OR '1'='1", 'comp_alpha', PROD, {'1001'}, '2026-01-01', '2026-01-10'),
            ('星河电商', 'comp_alpha', '其他产品', {'1001'}, '2026-01-01', '2026-01-10'),
            ('星河电商', 'comp_alpha', PROD, {'1003'}, '2026-01-01', '2026-01-10'),
            ('星河电商', 'comp_alpha', PROD, set(), '2026-01-01', '2026-01-10'),
        ]:
            ok, bps, msg, err = rc.resolve(self.db, *args)
            self.assertEqual((ok, bps), (False, None))
            self.assertTrue(msg and msg == err)
            self.assertNotIn('SECRET-REF', msg)
            self.assertNotIn('fin_chen', msg)
        _, _, split_msg, _ = rc.resolve(self.db, '星河电商', 'comp_alpha', PROD, {'1001', '1002'}, '2026-01-01', '2026-01-10')
        self.assertIn('拆分', split_msg)
        self.assertEqual(rc.api(self.db, 'GET', {'client': '星河电商', 'product': PROD}, self.fin, self.feed)['rows'][0]['id'], 2)


class ContractHttpTests(unittest.TestCase):
    def test_finance_entry_flows_to_agent_preview_without_ledger_write(self):
        from contextlib import closing
        import json
        import os
        from pathlib import Path
        import secrets
        import tempfile
        from unittest.mock import patch
        from urllib.parse import urlencode

        import server
        from test_server import Browser

        with tempfile.TemporaryDirectory() as tmp:
            feed_file = Path(tmp)/'agent.json'
            who = dict(advertiser_id='1800000000000000001', company_id='20001',
                       customer='合同联调样本', advertiser_name='样本店', mismatch=False)
            feed = dict(version=1, days={'2026-11-01': [dict(who, cost_cents=100000)],
                                         '2026-11-02': [dict(who, cost_cents=110000)]})
            feed_file.write_text(json.dumps(feed))
            pw = secrets.token_urlsafe(24)
            with patch.dict(os.environ, ERP_DB=str(Path(tmp)/'ledger.db'), ERP_DEMO='0',
                            ERP_ADMIN_USER='test-owner', ERP_ADMIN_PASSWORD=pw,
                            ERP_AGENT_READER='staff-test', ERP_AGENT_FILE=str(feed_file),
                            ERP_MATERIAL_FILE='', ERP_GROUP_EDITOR='staff-test'):
                server.initialize()
                with closing(server.connect()) as db, db:
                    digest = server.hash_password(pw)
                    db.executemany("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,?)",
                                   [('staff-test', digest, 'viewer'), ('finance-test', digest, 'editor')])
                    db.execute("INSERT INTO erp_job_roles SELECT id,'finance' FROM erp_users WHERE name='finance-test'")
                admin, finance, staff = Browser(), Browser(), Browser()
                for b, name in ((finance,'finance-test'), (staff,'staff-test'), (admin,'test-owner')):
                    self.assertEqual(b.call('/api/login',dict(username=name, password=pw))[0], 200)
                url = '/api/rebate-contracts'
                group = dict(client=who['customer'], product=PROD)
                listing = url+'?'+urlencode(group)
                scope = dict(group, account_id=who['advertiser_id'])
                create = dict(scope, action='create', start_date='2026-11-02', end_date='2026-11-02',
                              customer_bps=125, reference='TEST-FINANCE-ONLY')
                self.assertEqual(Browser().call(listing)[0], 401)
                self.assertEqual(staff.call(listing)[0], 403)
                self.assertEqual(staff.call(url, create)[0], 403)
                self.assertEqual(finance.call(url, create, csrf=False)[0], 403)
                self.assertEqual(finance.call(listing)[1]['rows'], [])
                status, saved = finance.call(url, create)
                self.assertEqual(status, 200, saved)
                self.assertEqual(saved['rows'][0]['created_by'], 'finance-test')
                self.assertEqual(admin.call(listing)[1], saved)
                self.assertEqual(finance.call(url, create)[0], 400)
                preview = dict(scope, algorithm='auto_2026', ref_start='2026-11-01', ref_end='2026-11-01',
                               start='2026-11-02', end='2026-11-02')
                path = '/api/ads/profit-preview'
                status, result = staff.call(path, preview)
                self.assertEqual(status, 200, result)
                self.assertEqual(result['customer'], 1375)
                self.assertIn('#1', result['customer_source'])
                self.assertNotIn('TEST-FINANCE-ONLY', str(result))
                self.assertNotIn('finance-test', str(result))
                self.assertIsNone(result['profit'])
                self.assertEqual(staff.call(path, dict(preview, customer_bps=0))[0], 400)
                self.assertEqual(admin.call(url, dict(action='void', id=1, reason='修订'))[0], 200)
                self.assertIsNone(staff.call(path, preview)[1]['customer'])
                with closing(server.connect()) as db:
                    for table in ('ad_policies','ad_accounts','ad_spend','ad_profit_snapshots'):
                        self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0], 0)
