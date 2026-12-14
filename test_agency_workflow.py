"""End-to-end finance checks using isolated ledgers, fictional users and no external API."""
import os
import secrets
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

import qianchuan_import
import server
from test_server import Browser


class AgencyWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        password = secrets.token_urlsafe(32)
        env = patch.dict(os.environ, ERP_DB=tmp.name+'/test.sqlite3', ERP_DEMO='0',
                         ERP_ADMIN_USER='agency-admin', ERP_ADMIN_PASSWORD=password)
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.admin, self.finance = Browser(), Browser()
        self.call('/api/login', dict(username='agency-admin', password=password))
        credentials = dict(username='agency-finance', password=secrets.token_urlsafe(32))
        self.call('/api/staff/credentials',dict(operation='create', **credentials))
        self.call('/api/staff',dict(username=credentials['username'], role='finance'))
        self.call('/api/login', credentials, user=self.finance)
        self.start, self.day = '2025-11-29', '2025-11-30'
        self.call('/api/ads/accounts',dict(client='甲',account_id='101',wallet_id='W',start_date=self.start))
        for day, amount in [(self.start,10000000),(self.day,11000000)]:
            self.call('/api/ads/spend',dict(account_id='101',date=day,spend=amount,eligible=amount))
        with closing(server.connect()) as db, db:
            qianchuan_import.apply_daily(db,[dict(advertiser_id='101',day=self.day,cost_cents=11000000)])
        self.policy = dict(client='甲',name='测试合同',start_date=self.start,end_date=self.day,
                           product='巨量千川',mode='flat',tiers=[dict(min=0,bps=100)])
        self.call('/api/ads/policies',dict(self.policy, policy_id='P',account_ids=['101']))
        self.receipt = dict(policy_id='P',date=self.start,amount=220000,expected_version=0)
        self.edit = dict(advertiser_id='101',day=self.day,cost_cents=12000000,
                         expected_version=0,reason='模拟平台修订')

    def call(self, path, body=None, expected=200, user=None):
        status, value = (user or self.admin).call(path, body)
        self.assertEqual(status, expected, (path,value))
        return value

    def test_old_estimate_withdrawn_and_recalculation_matches_policy(self):
        quote = dict(client='甲',account_ids=['101'],product='巨量千川',ref_start=self.start,
                     ref_end=self.start,start=self.day,end=self.day,quality_bps=1000,
                     first_bps=1000,customer_bps=100,target_bps=1500)
        overview = '/api/agency-overview?day='+self.day
        control = '/api/finance-control'
        close = dict(action='close',through=self.day,reason='模拟对账')
        def save(profit):
            result = self.call('/api/ads/profit-preview',quote)
            self.assertEqual(result['profit'],profit)
            self.call('/api/ads/profits',dict(quote,version=result['version']))
            return result['version']
        old = save(33333)
        self.assertEqual(self.call(overview)['profit'],33333)
        self.call('/api/reconcile', self.edit)
        pending = self.call(overview)
        self.assertIsNone(pending['profit'])
        self.assertEqual(pending['known'],11000000)
        self.assertEqual(pending['snapshots'][0]['status'],'待复核')
        self.assertEqual(len(self.call(control+'?through='+self.day)['preflight']['pending_review']),1)
        self.call('/api/ads/profits',dict(quote,version=old),400)
        self.call('/api/ads/confirmations',self.receipt,400)
        self.call(control,close,400)
        row = self.call('/api/ads/rebates?date='+self.day)['rows'][0]
        self.assertIsNone(row['estimated'])
        self.assertEqual(row['review'],dict(day=self.day,account_id='101'))
        post = dict(self.edit,expected_version=1,ledger_version=1,eligible_cents=12000000)
        self.call('/api/reconcile/post-review',post,400)
        self.call('/api/reconcile/post-review',post,user=self.finance)
        self.call('/api/reconcile/post-review',post,409,user=self.finance)
        stale = self.call(overview)
        self.assertEqual((stale['known'],stale['profit'],stale['snapshots'][0]['status']),
                         (12000000,None,'待重算'))
        self.call('/api/ads/profits',dict(quote,version=old),409)
        save(90000)
        result = self.call(overview)
        self.assertEqual((result['profit'],result['covered'],result['included']),(90000,12000000,1))
        self.assertEqual([r['status'] for r in result['snapshots']],['计入','待重算'])
        self.assertEqual(result['snapshots'][1]['profit'],33333)
        self.call('/api/ads/confirmations',self.receipt)
        self.assertEqual(self.call('/api/ads/rebates?date='+self.day)['rows'][0]['difference'],0)
        self.assertEqual(self.call(control+'?through='+self.day)['preflight']['missing_days'],0)
        self.call(control,close)
        self.call('/api/reconcile',dict(self.edit,expected_version=1,cost_cents=12500000),409)
        closed = self.call('/api/reconcile?day='+self.day)
        self.assertTrue(closed['closed'])
        self.assertFalse(closed['editable'] or closed['can_post'])
        source = closed['rows'][0]
        self.assertEqual((source['cost_cents'],source['ledger_cents']),(11000000,12000000))
        with closing(server.connect()) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_confirmation_rechecks_after_approval_and_respects_different_account_scopes(self):
        self.call('/api/ads/accounts',dict(client='甲',account_id='102',wallet_id='W',start_date=self.start))
        self.call('/api/ads/accounts',dict(client='乙',account_id='103',wallet_id='V',start_date=self.start))
        self.call('/api/ads/policies',dict(self.policy,policy_id='S',account_ids=['102']))
        self.call('/api/ads/policies',dict(self.policy,policy_id='Pooled',layer='agency',pooled_clients=['甲','乙']))
        self.call('/api/reconcile',self.edit)
        self.call('/api/ads/confirmations',dict(self.receipt,policy_id='S'))
        self.call('/api/ads/confirmations',dict(self.receipt,policy_id='Pooled'),400)
        self.call('/api/reconcile/post-review', dict(self.edit,expected_version=1,ledger_version=1,
                                                     eligible_cents=5000000),user=self.finance)
        self.call('/api/finance-control',dict(action='enable',reason='开启双审'))
        req = self.call('/api/ads/confirmations',self.receipt,user=self.finance)['pending_approval']
        self.call('/api/reconcile',dict(self.edit,expected_version=1,cost_cents=12500000))
        self.call('/api/finance-control',dict(action='approve',reason='核对',id=req),400)
        with closing(server.connect()) as db:
            self.assertIsNone(db.execute("SELECT * FROM ad_confirmations WHERE policy_id='P'").fetchone())

    def test_legacy_snapshots_excluded_from_overview_profit_summary(self):
        import json
        quote = dict(client='甲',account_ids=['101'],product='巨量千川',ref_start=self.start,
                     ref_end=self.start,start=self.day,end=self.day,quality_bps=1000,
                     first_bps=1000,customer_bps=100,target_bps=1500)
        current = self.call('/api/ads/profit-preview', quote)
        with closing(server.connect()) as db, db:
            for idx, rule in enumerate(('threshold_v2', 'proportional_v1', None), 1):
                legacy = dict(current, growth=0, growth_rate_pct=0.0, met=False,
                              total=current['total'] - current['growth'],
                              profit=-40000, version=f'legacy-wf-{idx}')
                if rule is None:
                    legacy.pop('growth_rule', None)
                else:
                    legacy['growth_rule'] = rule
                db.execute(
                    "INSERT INTO ad_profit_snapshots(client,version,actor,created_at,result) VALUES(?,?,?,?,?)",
                    ('甲', legacy['version'], '历史财务', '2025-11-30 09:00:00',
                     json.dumps(legacy, ensure_ascii=False)))
        self.call('/api/ads/profits', dict(quote, version=current['version']))
        view = self.call('/api/agency-overview?day=' + self.day)
        self.assertEqual((view['included'], view['profit'], view['covered']), (1, 33333, 11000000))
        self.assertEqual([s['status'] for s in view['snapshots']], ['计入', '待重算', '待重算', '待重算'])


class AgencyScale(unittest.TestCase):
    def test_40_clients_200_accounts_30_days(self):
        import json
        import sqlite3
        import ads
        import ad_profit
        import agency_overview
        import reconciliation
        with closing(sqlite3.connect(':memory:')) as db:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            ads.init(db)
            reconciliation.init(db)
            staged=[]
            for n in range(40):
                client=f'模拟客户{n:02d}'
                for j in range(5):
                    key=str(1000+n*5+j)
                    ads.account(db, dict(account_id=key,client=client,wallet_id=client,start_date='2025-11-01'))
                    for i in range(1,31):
                        day=f'2025-11-{i:02d}'
                        ads.spend_row(db,dict(account_id=key,date=day,spend=100000,eligible=80000))
                        staged.append(dict(advertiser_id=key,day=day,cost_cents=100000))
                quote=dict(client=client,ref_start='2025-11-01',ref_end='2025-11-15',
                           start='2025-11-16',end='2025-11-30',quality_bps=1000,
                           first_bps=1000,customer_bps=25)
                version=ad_profit.preview(db,quote)['version']
                ad_profit.save(db,dict(quote,version=version,_actor='模拟财务'))
            qianchuan_import.apply_daily(db,staged)
            before=db.total_changes
            view=agency_overview.overview(db,'2025-11-30')
            self.assertEqual(db.total_changes,before)
            json.dumps(view,allow_nan=False)
            self.assertEqual((len(view['customers']),view['posted'],view['spend']),(40,200,20000000))
            self.assertEqual((view['month']['posted'],view['month']['spend']),(6000,600000000))
            self.assertEqual((view['included'],view['covered'],view['profit']),(40,300000000,750000))
            self.assertFalse(view['pending'])
            reconciliation.correct(db,dict(staged[-1],expected_version=0,cost_cents=100001,
                                           reason='复核一分钱',_actor='模拟运营'))
            view=agency_overview.overview(db,'2025-11-30')
            self.assertEqual((len(view['pending']),view['included'],view['profit']),(1,39,731250))
            self.assertEqual((view['known'],view['month']['known']),(20000000,600000000))

    def test_legacy_db_upgrade_and_idempotency(self):
        import sqlite3
        import ads
        with closing(sqlite3.connect(':memory:')) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            ads.init(db)
            ads.account(db, dict(account_id='101', client='甲', wallet_id='W', start_date='2025-11-01'))
            db.execute('DROP INDEX ix_ad_client_account_start')
            indexes = {r['name'] for r in db.execute("PRAGMA index_list('ad_accounts')")}
            self.assertNotIn('ix_ad_client_account_start', indexes)
            ads.init(db)
            ads.init(db)
            indexes = {r['name'] for r in db.execute("PRAGMA index_list('ad_accounts')")}
            self.assertIn('ix_ad_client_account_start', indexes)
            cols = [r['name'] for r in db.execute("PRAGMA index_info('ix_ad_client_account_start')")]
            self.assertEqual(cols, ['client', 'account_id', 'start_date'])
            row = db.execute("SELECT client, account_id, start_date FROM ad_accounts WHERE account_id='101'").fetchone()
            self.assertEqual(tuple(row), ('甲', '101', '2025-11-01'))
