import json
import os
import tempfile
import unittest
from unittest.mock import patch

import agent_feed
import agent_month
import test_staff_scope


def sample():
    row=dict(customer='客户甲',company_id='10',advertiser_id='9007199254740993128',advertiser_name='甲铺',
             cost_cents=700,bid_cents=800,mismatch=False)
    return dict(version=1,days={
        '2026-11-30':[row],
        '2026-12-01':[row,dict(row,advertiser_id='99',cost_cents=0,mismatch=True)],
        '2026-12-03':[dict(row,company_id='20',customer='客户乙',cost_cents=150)],
        '2026-12-04':[dict(row,company_id='20',customer='乙新名',cost_cents=100)],
        '2026-12-05':[]})


class Month(unittest.TestCase):
    def test_prior_owner_missing_and_reported_zero(self):
        data=sample()
        result=agent_month.read(data)
        self.assertEqual(result['day'],'2026-12-04')
        self.assertEqual(result['missing_days'],['2026-12-02'])
        a,b,c=result['rows']
        self.assertEqual((a['company_id'],a['cost_cents'],a['bid_cents']),('10',700,800))
        self.assertEqual((b['company_id'],b['cost_cents'],b['bid_cents']),('20',250,1600))
        self.assertEqual((a['other_days'],b['other_days']),(2,1))
        self.assertEqual(a['unreported'],b['unreported'])
        self.assertEqual(a['unreported'],['2026-12-02'])
        self.assertEqual([x['day'] for x in b['entries']],['2026-12-03','2026-12-04'])
        self.assertEqual((b['customer'],b['aliases']),('乙新名',['客户乙']))
        self.assertTrue(c['mismatch'])
        self.assertEqual(c['cost_cents'],0)
        self.assertEqual(len(c['unreported']),3)
        self.assertEqual(agent_month.read(data,'2026-12-02')['rows'][0]['other_days'],0)
        self.assertEqual(agent_month.read(data,'2026-10-31')['rows'],[])
        self.assertEqual(len(agent_feed.daily(data,'2026-12-04')['rows']),1)

    def test_reject_duplicate_bad_id_invalid_date_and_overflow(self):
        data=sample()
        for day in ['2026-02-29','12/1/2026']:
            with self.assertRaises(ValueError):
                agent_month.read(data,day)
        for change in [dict(advertiser_id='99'), dict(company_id=''),dict(cost_cents=2**53-1)]:
            data=sample()
            data['days']['2026-12-01'][0].update(change)
            with self.assertRaises(ValueError):
                agent_month.read(data)


class MonthHTTP(unittest.TestCase):
    setUp=test_staff_scope.Assignment.setUp

    def test_agent_only(self):
        path='/api/reconcile?view=month'
        self.b('/api/login',self.login)
        self.b(path,expected=403)
        with tempfile.NamedTemporaryFile() as f:
            f.write(json.dumps(sample()).encode())
            f.flush()
            with patch.dict(os.environ,ERP_AGENT_READER='scoped-ops',ERP_AGENT_FILE=f.name):
                report=self.b(path+'&day=2026-12-02')
                self.assertEqual(len(report['rows']),2)
                self.assertFalse(report['can_post'] or report['editable'])
                self.b(path+'&directory=1',expected=400)
                self.b(path+'&day=2026-02-29',expected=400)
                self.b('/api/reconcile',{},expected=403)
