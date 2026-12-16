import unittest
import json
import os
import tempfile
from unittest.mock import patch

import agent_feed
import agent_read
from contextlib import closing

import ads
import qianchuan_import
import reconciliation
import server
import test_staff_scope
from qa.accept_http import HTTP

BIG_ID = '900719925474099301'


class TestReconcileSearch(unittest.TestCase):
    setUp = test_staff_scope.Assignment.setUp

    def _seed_cases(self):
        with closing(server.connect()) as db, db:
            ads.account(db, dict(client='甲', account_id='104', wallet_id='shared', start_date='2026-01-10'))
            ads.account(db, dict(client='甲', account_id=BIG_ID, wallet_id='shared', start_date=self.day))
            ads.account(db, dict(client='甲', account_id='201', wallet_id='shared', start_date=self.day,
                                 product='信息流'))
            qianchuan_import.apply_daily(db, [dict(advertiser_id=BIG_ID, day='2026-01-06', cost_cents=0)])
            db.execute("INSERT INTO ad_spend(account_id,date,spend,eligible) VALUES ('101','2026-01-09',50,50)")
            db.execute("INSERT INTO ad_spend(account_id,date,spend,eligible) VALUES (?,'2026-01-07',0,0)", (BIG_ID,))
            db.execute("INSERT INTO ad_spend(account_id,date,spend,eligible) VALUES ('104','2026-01-05',100,100)")
            db.execute("INSERT INTO ad_spend(account_id,date,spend,eligible) VALUES ('201','2026-01-12',100,100)")
            db.execute("INSERT INTO qianchuan_daily(day,advertiser_id,customer,cost_cents) "
                       "VALUES ('2026-01-05','104','甲',100)")
            db.execute("INSERT INTO qianchuan_daily(day,advertiser_id,customer,cost_cents) "
                       "VALUES ('2026-01-10','101','乙',200)")
            db.execute("INSERT INTO qianchuan_daily(day,advertiser_id,customer,cost_cents) "
                       "VALUES ('2026-01-11','103','甲',200)")
            db.execute("INSERT INTO qianchuan_daily(day,advertiser_id,customer,cost_cents) "
                       "VALUES ('2026-01-12','201','甲',200)")

    def _by_id(self, rows):
        by_id = {}
        for row in rows:
            self.assertEqual(set(row), {'advertiser_id', 'customer', 'latest_day'})
            self.assertIsInstance(row['advertiser_id'], str)
            by_id[row['advertiser_id']] = row
        self.assertEqual(len(by_id), len(rows))
        return by_id

    def test_directory_sources_zero_precision_and_no_leak(self):
        self._seed_cases()
        with closing(server.connect()) as db:
            prod = self._by_id(reconciliation.directory(db, demo=False, uid=None))
            self.assertEqual(prod, {
                '101': {'advertiser_id': '101', 'customer': '甲', 'latest_day': self.day},
                '102': {'advertiser_id': '102', 'customer': '甲', 'latest_day': self.day},
                '103': {'advertiser_id': '103', 'customer': '乙', 'latest_day': '2026-01-04'},
                '104': {'advertiser_id': '104', 'customer': '甲', 'latest_day': None},
                BIG_ID: {'advertiser_id': BIG_ID, 'customer': '甲', 'latest_day': '2026-01-06'},
            })
            demo = self._by_id(reconciliation.directory(db, demo=True, uid=None))
            self.assertEqual(demo, {
                '101': {'advertiser_id': '101', 'customer': '甲', 'latest_day': '2026-01-09'},
                '102': {'advertiser_id': '102', 'customer': '甲', 'latest_day': None},
                '103': {'advertiser_id': '103', 'customer': '乙', 'latest_day': None},
                '104': {'advertiser_id': '104', 'customer': '甲', 'latest_day': None},
                BIG_ID: {'advertiser_id': BIG_ID, 'customer': '甲', 'latest_day': '2026-01-07'},
            })

    def test_http_directory_auth_scope_and_demo(self):
        self._seed_cases()
        anon = HTTP('pair')
        self.addCleanup(anon.close)
        anon.call('/api/reconcile?directory=1', expected=401)

        self.b('/api/login', self.login)
        self.b('/api/reconcile?directory=1', expected=403)

        self.a('/api/staff', dict(username='scoped-ops', role='operations'))
        self.a(self.scope, self.request)
        self.b('/api/login', self.login)
        scoped = self.b('/api/reconcile?directory=1')
        self.assertEqual(set(scoped), {'demo', 'accounts'})
        self.assertIs(scoped['demo'], False)
        self.assertEqual(scoped['accounts'], [
            {'advertiser_id': '101', 'customer': '甲', 'latest_day': self.day},
        ])

        self.a(self.scope, dict(self.request, expected_version=1,
                                grants=[dict(client='甲', accounts=['104', BIG_ID])]))
        self.b('/api/login', self.login)
        granted = self._by_id(self.b('/api/reconcile?directory=1')['accounts'])
        self.assertEqual(granted, {
            '104': {'advertiser_id': '104', 'customer': '甲', 'latest_day': None},
            BIG_ID: {'advertiser_id': BIG_ID, 'customer': '甲', 'latest_day': '2026-01-06'},
        })

        self.a(self.scope, dict(self.request, expected_version=2, grants=[]))
        self.b('/api/login', self.login)
        self.assertEqual(self.b('/api/reconcile?directory=1'), {'demo': False, 'accounts': []})

        admin_res = self.a('/api/reconcile?directory=1')
        self.assertEqual(set(admin_res), {'demo', 'accounts'})
        self.assertIs(admin_res['demo'], False)
        self.assertEqual(set(self._by_id(admin_res['accounts'])), {'101', '102', '103', '104', BIG_ID})

        self.a('/api/reconcile?directory=1&day=' + self.day, expected=400)
        self.a('/api/reconcile?directory=0', expected=400)
        with closing(server.connect()) as db:
            with self.assertRaises(ValueError):
                reconciliation.directory(db, demo=True, uid=1)

    def test_financial_view_does_not_extend_sales_permissions(self):
        root='/api/trade/orders?source=jackyun&view='
        with patch.dict(os.environ, ERP_JKY_FINANCE_FILE="", ERP_AGENT_READER=""):
            self.a('/api/staff',dict(username='scoped-ops',role='finance'))
            self.b('/api/login',self.login)
            self.assertEqual(self.b(root+'finance&kind=customer_balance')['state'],'unconfigured')
            financial=root+'finance&kind=sales&exact_unit='
            self.assertEqual(self.b(financial+'Alpha')['exact_unit'],'Alpha')
            self.b(financial,expected=400)
            self.b(financial+'Alpha&exact_unit=Beta',expected=400)
            self.b(root+'evidence',expected=403)
            self.b('/api/trade/orders?source=jackyun',expected=403)
            self.a('/api/staff',dict(username='scoped-ops',role='operations'))
            self.b('/api/login', self.login)
            self.b(root+'finance&kind=payable',expected=403)
            self.b(financial+'Alpha',expected=403)
            self.b(root+'evidence',expected=403)

    def test_internal_viewer_feed_readonly_separate_from_ledger(self):
        bid = dict(agent_id=22, advertiser_id=int(BIG_ID), advertiser_name='直销店',
                   company_id=45, company_name='直销客户', stat_cost=320, cash_cost=300,
                   roi2_cost=310, grant_cost=20)
        dates = ['2026-01-%02d' % i for i in range(1, 15)]
        snaps = [dict(day=day, agent_id=22, bids=[bid], bills=[]) for day in dates]
        feed = agent_feed.project(snaps, 22)
        with tempfile.NamedTemporaryFile() as f:
            f.write(json.dumps(feed).encode())
            f.flush()
            with patch.dict(os.environ, ERP_AGENT_READER='scoped-ops', ERP_AGENT_FILE=f.name):
                self.assertTrue(self.b('/api/login', self.login)['agent_feed'])
                day = self.b('/api/reconcile')
                self.assertEqual(day['day'], dates[-1])
                self.assertFalse(day['editable'] or day['can_post'] or day['demo'])
                self.assertEqual(day['rows'][0]['month_cost_cents'], 14 * 310)
                self.assertEqual(self.b('/api/reconcile?directory=1')['accounts'][0]['advertiser_id'], BIG_ID)
                historic = self.b('/api/reconcile?directory=profit')['accounts'][0]
                self.assertEqual(historic['advertiser_id'],BIG_ID)
                self.assertEqual(historic['first_day'],dates[0])
                self.assertNotIn('cost_cents',historic)
                self.assertEqual(self.b('/api/reconcile?day=2026-01-15')['rows'], [])
                self.b('/api/reconcile', {}, expected=403)
                self.b('/api/reconcile/post-review', {}, expected=403)
                self.b('/api/ads/profits', {}, expected=403)
                self.b('/api/ads/profits?client=sample',expected=403)
                self.b('/api/ads/profits?client=sample&material_version=1',expected=403)
                self.b('/api/trade/orders?source=jackyun&snapshot=csv',expected=400)
                source='/api/trade/orders?source=jackyun&view='
                with patch.dict(os.environ,ERP_JKY_ORDERS_FILE='',ERP_JKY_FINANCE_FILE=''):
                    self.assertEqual(self.b(source+'evidence')['state'],'unavailable')
                    self.assertEqual(self.b(source+'finance&kind=sales')['state'],'unconfigured')
                    self.b(source+'evidence&snapshot=csv',expected=400)
                    self.b(source+'finance&kind=unknown',expected=400)
                with patch.dict(os.environ,ERP_AGENT_READER='other'):
                    self.b(source+'evidence',expected=403)
                    self.b(source+'finance&kind=sales',expected=403)
                body = dict(client='直销客户', account_id=BIG_ID, algorithm='auto_2026')
                out = self.b('/api/ads/profit-preview', body)
                self.assertEqual(out['period']['spend'], 2170)
                self.assertTrue(out['complete'])
                self.assertIsNone(out['profit'])
                self.assertIsNone(out['version'])
                self.assertIsNone(out['customer'])
                self.assertEqual(out['inputs']['end'], dates[-1])
                with patch.dict(os.environ, ERP_AGENT_READER='someone-else'):
                    self.b('/api/reconcile?directory=1', expected=403)
                for denied in (dict(role='customer'),dict(role='viewer',ad_scoped=True)):
                    self.assertFalse(agent_read.allowed(dict(denied,name='scoped-ops'),False))
                self.assertFalse(agent_read.allowed(dict(role='admin'),True))
                self.a(self.scope,self.request)
                self.assertFalse(self.b('/api/login',self.login)['agent_feed'])
                self.b('/api/reconcile?directory=1',expected=403)
        manual = dict(client='直销客户',ref_start=dates[0],ref_end=dates[6],start=dates[7],end=dates[-1],
                      quality_bps=1000,first_bps=1000,customer_bps=0)
        self.assertEqual(agent_read.profit(feed,manual)['profit'], 11)
        feed['days'][dates[0]][0]['mismatch']=True
        with self.assertRaises(ValueError):
            agent_read.profit(feed,manual)
        feed['days'].pop(dates[0])
        self.assertFalse(agent_read.profit(feed,manual)['complete'])
