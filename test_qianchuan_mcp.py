import datetime as dt
import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

import ads
import center
import qianchuan_mcp as m
import server
import test_center_http

ID = '1888000000000001'
CONFIG = dict(channel='qianchuan_mcp', account_ids=[])
KEY = 'unit-test-key-1234567890'
DAY = '2025-12-01'


def bind(db):
    ads.account(db, dict(account_id=ID, product='巨量千川', client='客户甲',wallet_id='W',start_date='2020-01-01'))


def rpc(method, params, rpc_id):
    assert method == 'tools/call'
    if params['name'] == m.INFO:
        assert params['arguments']=={'advertiser_ids':[int(ID)]}
        return {'structuredContent':dict(code=0,data=[dict(id=int(ID),company='客户甲')])}
    assert params['name'] == m.REPORT
    args=params['arguments']
    assert args['advertiser_id']==int(ID) and args['fields']==['stat_cost']
    assert args['start_date'][0:10]==args['end_date'][0:10]
    assert args['start_date'].endswith('00:00:00') and args['end_date'].endswith('23:59:59')
    return {'content':[dict(type='text',text=json.dumps(dict(code=0,data={'stat_cost':123.45})))]}


class Channel(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:',isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        ads.init(self.db)
        bind(self.db)

    def test_reject_invalid(self):
        for ids in [[int(ID)], [ID,ID], ['0'], ['-1'], ['123']*51]:
            with self.assertRaises(m.CenterError):
                m.validate(dict(CONFIG,account_ids=ids))
        with self.assertRaises(m.CenterError):
            m.validate(dict(CONFIG,url='https://example.org'))
        with self.assertRaises(m.CenterError):
            m.validate_key(KEY+'\r\n')
        with self.assertRaises(m.CenterError):
            m.read(rpc,'modify',{},1)

    def test_mismatch_and_errors(self):
        for data in [[],[dict(id=int(ID),company='客户乙')],[dict(id=12,company='客户甲')]]:
            with patch.object(m,'connect',return_value=lambda *_:{'structuredContent':dict(code=0,data=data)}):
                with self.assertRaises(m.CenterError):
                    m.run(self.db,CONFIG,KEY,'sync',DAY)
        self.assertFalse(m.stage.list_daily(self.db,DAY))
        for amount in [None,False,-1,'0.111','NaN','', '1e2']:
            with self.assertRaises(m.CenterError):
                m.daily(lambda *_:{'structuredContent':dict(code=0,data={'stat_cost':amount})},ID,DAY,3)
        with self.assertRaises(m.CenterError) as err:
            m.read(lambda *_:{'structuredContent':dict(code=403,message=KEY)},m.REPORT,{},3)
        self.assertNotIn(KEY,str(err.exception))

    def test_bounded_rate_limit(self):
        limited = dict(isError=True, structuredContent={'code':40100})
        with patch('qianchuan_mcp.time.sleep') as sleep:
            with self.assertRaisesRegex(m.CenterError,'限流'):
                m.daily(lambda *_:limited,ID,DAY,3)
            self.assertEqual([item.args[0] for item in sleep.call_args_list],[3,9])

    def test_discover_unmapped_without_creating_account(self):
        self.db.execute("DELETE FROM ad_accounts")
        with patch.object(m,'connect',return_value=rpc):
            config=dict(CONFIG,account_ids=[ID])
            result=m.run(self.db,config,KEY,'test',DAY)
            self.assertEqual(result['pending'],1)
            self.assertIsNone(result['matches'][0]['customer'])
            with self.assertRaises(m.CenterError):
                m.run(self.db,config,KEY,'preview',DAY)
        self.assertEqual(m.stage.mapped_ids(self.db,DAY),[])

    def test_http_worker(self):
        test=test_center_http.CenterHTTPTests()
        self.addCleanup(test.doCleanups)
        test.setUp()
        test.login()
        day=(center.now().date()-dt.timedelta(days=1)).isoformat()
        endpoint='/api/center'
        with closing(server.connect()) as db,patch.object(m,'connect',return_value=rpc):
            with db:
                bind(db)
            test.http.call(endpoint,dict(channel=CONFIG['channel'],action='save',version=0,secret=KEY,config=CONFIG))
            params=dict(channel=CONFIG['channel'],version=1,day=day)
            test.http.call(endpoint,dict(params,action='sync'),expected=400)
            for action in ['test','preview','sync','sync']:
                test.http.call(endpoint,dict(params,action=action))
                self.assertTrue(center.process_one(db))
                state=test.state()
                self.assertNotIn(KEY,str(state))
                self.assertTrue(state['qianchuan_check']['rows'][0]['matched'])
                self.assertNotIn('qianchuan_check',center.status(db,False,False))
                self.assertEqual(state['runs'][0]['state'],'success',state['runs'][0])
                rows=test.http.call(endpoint+'?daily='+day)['rows']
                if action=='sync':
                    self.assertEqual([r['cost_cents'] for r in rows],[12345])
                else:
                    self.assertEqual(rows,[])
            self.assertEqual(db.execute('select count(*) from ad_spend').fetchone()[0],0)
