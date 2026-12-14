import secrets
import sqlite3
import unittest

import ads
import ad_profit
import agency_overview
import reconciliation
import test_center_http


class AgencyOverviewTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        ads.init(db)
        reconciliation.init(db)
        self.day = '2026-01-03'
        ads.account(db,dict(account_id='101',client='甲',wallet_id='A',start_date='2026-01-01'))

    def view(self):
        return agency_overview.overview(self.db,self.day)

    def test_missing_zero_and_partial_collection(self):
        self.assertIsNone(self.view()['known'])
        ads.spend_row(self.db,dict(account_id='101',date=self.day,spend=0,eligible=0))
        self.assertEqual(self.view()['spend'],0)
        ads.account(self.db,dict(account_id='102',client='乙',wallet_id='B',start_date=self.day))
        for ref,due in [('L','2026-01-02'), ('N',self.day)]:
            ads.add_advance(self.db,dict(client='甲',ref=ref,date='2026-01-01',due=due,amount=10000))
        ads.repay(self.db,dict(ref='R',advance_ref='L',date=self.day,amount=3000))
        r=self.view()
        self.assertEqual((r['known'],r['spend'],r['posted'],r['overdue'],r['outstanding']),
                         (0,None,1,7000,17000))
        self.assertIsNone(r['profit'])

    def test_profit_no_double_count_or_stale(self):
        for day in ['2026-01-01',self.day]:
            ads.spend_row(self.db,dict(account_id='101',date=day,spend=10000,eligible=0))
        for rate in (100,200):
            p=dict(client='甲',ref_start='2026-01-01',ref_end='2026-01-01',start=self.day,
                   end=self.day,quality_bps=0,first_bps=0,customer_bps=rate)
            ad_profit.save(self.db,dict(p,_actor='财务',version=ad_profit.preview(self.db,p)['version']))
            if rate==100:
                self.assertEqual(self.view()['profit'],-100)
        self.assertIsNone(self.view()['profit'])
        self.assertEqual([s['status'] for s in self.view()['snapshots']],['重叠']*2)
        ads.spend_row(self.db,dict(account_id='101',date=self.day,spend=12300,eligible=0,expected_version=1))
        self.assertEqual([s['status'] for s in self.view()['snapshots']],['待重算']*2)

    def test_http_role(self):
        t=test_center_http.CenterHTTPTests()
        self.addCleanup(t.doCleanups)
        t.setUp()
        call=t.http.call
        path='/api/agency-overview'
        call(path,expected=401)
        t.login()
        self.assertEqual(call(path+'?day='+self.day)['day'],self.day)
        call(path+'?day=2099-01-01',expected=400)
        pw=secrets.token_urlsafe(30)
        call('/api/staff/credentials',dict(operation='create',username='limited',password=pw))
        call('/api/logout',{})
        call('/api/login',dict(username='limited',password=pw))
        call(path,expected=403)

    def test_month_boundary_partial_zero_and_late_activation(self):
        db=self.db
        ads.account(db,dict(account_id='202',client='乙',wallet_id='B',start_date='2026-01-02'))
        ads.account(db,dict(account_id='303',client='丙',wallet_id='C',start_date='2026-01-04'))
        for key,day,amount in [('101',1,0),('202',2,10),('101',3,25),('202',4,9999)]:
            ads.spend_row(db,dict(account_id=key,date=f'2026-01-{day:02d}',spend=amount,eligible=0))
        changes=db.total_changes
        r=self.view()
        self.assertEqual(db.total_changes,changes)
        self.assertEqual(r['month'],dict(expected=5,posted=3,known=35,spend=None))
        self.assertEqual([row['spend'] for row in r['trend']],[0,None,None])
        self.assertEqual([row['known'] for row in r['trend']],[0,10,25])
        self.assertEqual((r['accounts'],r['posted'],r['known'],r['spend']),(2,1,25,None))
        self.assertEqual({c['client']:c['accounts'][0]['missing'] for c in r['customers']},
                         {'甲':['2026-01-02'],'乙':['2026-01-03']})
        no_data=agency_overview.overview(db,'2025-12-31')
        self.assertEqual((no_data['month']['known'],no_data['month']['spend'],no_data['customers']),
                         (None,None,[]))
        feb=agency_overview.overview(db,'2026-02-01')
        self.assertEqual(feb['month'],dict(expected=3,posted=0,known=None,spend=None))

    def test_age_buckets_apply_partial_payments_only_through_cutoff(self):
        for i,age in enumerate((0,1,7,8,30,31,90,91)):
            due=ads.asday(self.day)-age*ads.DAY
            ads.add_advance(self.db,dict(client='甲',ref=str(i),date='2025-09-01',due=str(due),amount=10000))
        for ref,day,amount in [('A',self.day,2900),('B','2026-01-04',7100)]:
            ads.repay(self.db,dict(ref=ref,advance_ref='7',date=day,amount=amount))
        r=self.view()
        self.assertEqual([a['amount'] for a in r['aging']],[10000,20000,20000,20000,7100])
        self.assertEqual((r['outstanding'],r['overdue'],r['customers'][0]['oldest']),(77100,67100,91))
        self.assertEqual([p['ref'] for p in r['advances'][0]['payments']],['A'])
        self.assertEqual(agency_overview.overview(self.db,'2026-01-04')['outstanding'],70000)
