import copy
import json
from pathlib import Path
import sqlite3
import subprocess
import unittest
from unittest.mock import patch

import jackyun_sync as j
import trade

START='2026-12-01 00:00:00'
END='2026-12-01 23:59:59'


class JackyunTests(unittest.TestCase):
    def setUp(self):
        self.config=json.loads(Path(j.__file__).with_name('mapping.example.json').read_text())
        self.official=copy.deepcopy(self.config['response'])
        self.config['response']=dict(code='code',success='0',orders='result.data.tradeInfoList',total='result.data.totalCount')
        self.config.update(groups={'A':{'ref':'G1'}},statuses={'52':'已发货','12':'待发货','99':'已取消'},
                           warehouses={'1':'品牌仓'},status_dates={'52':'consignTime','12':'tradeTime','99':'cancelTime'})
        self.order={'tradeId':'203','tradeNo':'JK203','tradeTime':START,'consignTime':END,'cancelTime':END,'gmtModified':END,'tradeStatus':52,
                    'shopId':'A','tradeOrderColumnExt':{'customizeTradeColumn1':'ref'},'warehouseCode':1,'isDelete':False,
                    'chargeCurrencyCode':'CNY','goodsDetail':[{'subTradeId':'227','goodsNo':'tea','sellCount':3,
                                                            'customerTotal':'27.03'}]}
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        trade.init(self.db)
        trade.create_group(self.db,{'code':'G1','name':'团','brand':'上游','client':'下游',
                                    'starts_on':'2026-12-01','ends_on':'2026-12-02',
                                    'items':[{'sku':'tea','name':'茶','warehouse':'品牌仓',
                                              'supply_cents':700,'cost_cents':500,'retail_cents':1300}]})
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def collect(self, pages, total, size=1):
        requests=[]
        def fetch(payload):
            requests.append(payload)
            return {'code':0,'result':{'data':{'tradeInfoList':pages[payload['pageIndex']], 'totalCount':total}}}
        rows=j.collect(self.config,START,END,size,fetch)
        return rows,requests

    def test_official_cursor_contract(self):
        self.config['response']=self.official
        other=dict(self.order,tradeId='204',tradeNo='JK204')
        def fetch(req):
            self.assertIn('scrollId',req['fields'].split(','))
            n=req['pageIndex']
            self.assertEqual(req['scrollId'],['','cursor-two'][n])
            return dict(code=200,result=dict(data=dict(totalResults=2,scrollId='cursor-two',
                                                        trades=[[self.order],[other]][n])))
        self.assertEqual(len(j.collect(self.config,START,END,1,fetch)),2)
        with self.assertRaisesRegex(j.SyncError,'游标'):
            j.collect(self.config,START,END,1,lambda req:dict(code=200,result=dict(data=dict(
                totalResults=2,trades=[self.order]))))
        with self.assertRaisesRegex(j.SyncError,'200'):
            j.collect(self.config,START,END,201,self.fail)

    def test_seven_day_window_before_fetch(self):
        def fetch(payload):
            return {'code':0,'result':{'data':{'tradeInfoList':[], 'totalCount':0}}}
        self.assertEqual(j.collect(self.config,START,'2026-12-08 00:00:00',10,fetch),[])
        with self.assertRaisesRegex(j.SyncError,'7 天'):
            j.collect(self.config,START,'2026-12-08 00:00:01',10,self.fail)

    def test_mixed_window_claim_and_replay(self):
        other=copy.deepcopy(self.order)
        other.update(tradeId='204',tradeNo='JK204',tradeOrderColumnExt={})
        rows,_=self.collect([[self.order,other]],2,2)
        counts=j.import_window(self.db,rows,True)
        self.assertEqual((counts['inserted'],counts['pending']),(1,1))
        held=trade.api(self.db,'GET','/claims',{},{})['rows'][0]
        self.assertEqual(held['candidates'],['G1'])
        with self.db:
            data=dict(source_id=held['source_id'],group_code='G1',_actor='运营一')
            trade.api(self.db,'POST','/claims',data,{})
            self.assertTrue(trade.api(self.db,'POST','/claims',data,{})['duplicate'])
        self.assertEqual(j.import_window(self.db,rows,True)['unchanged'],2)
        self.assertEqual(j.import_window(self.db,rows,True)['unchanged'],2)
        self.assertEqual(self.db.execute('SELECT SUM(ar_cents) FROM tr_lines').fetchone()[0],4200)
        self.assertEqual(trade.api(self.db,'GET','/claims',{},dict(history='1'))['rows'][0]['actor'],'运营一')

    def test_changing_total_restarts_whole_window(self):
        other=dict(self.order,tradeId="204",tradeNo="JK204")
        sequence=iter([(0,2,self.order),(1,3,other),(0,2,self.order),(1,2,other)])
        def fetch(request):
            page,total,order=next(sequence)
            self.assertEqual(request["pageIndex"],page)
            return {"code":0,"result":{"data":{"tradeInfoList":[order],"totalCount":total}}}
        rows=j.collect(self.config,START,END,1,fetch)
        self.assertEqual(len({r["source_id"] for r in rows}),2)

    def test_paging_money_and_retry(self):
        other=dict(self.order,tradeId='204',tradeNo='JK204')
        rows,requests=self.collect([[self.order],[other]],2)
        self.assertEqual([r['pageIndex'] for r in requests],[0,1])
        self.assertEqual(requests[0]['shopIds'],'A')
        self.assertEqual(requests[0]['startModified'],START)
        self.assertEqual(requests[0]['endModified'],END)
        self.assertEqual(rows[0]['retail_cents'],901)
        self.assertNotEqual(rows[0]['source_id'],rows[1]['source_id'])
        self.assertEqual(j.import_window(self.db,rows)['inserted'],2)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM tr_orders').fetchone()[0],0)
        self.assertEqual(j.import_window(self.db,rows,True)['inserted'],2)
        self.assertEqual(j.import_window(self.db,rows,True)['unchanged'],2)
        line=self.db.execute('SELECT * FROM tr_lines ORDER BY id').fetchone()
        self.assertEqual((line['ar_cents'],line['ap_cents'],line['net_sales_cents']),(2100,1500,2703))

    def test_null_price_status_evolution_and_single_transaction(self):
        item=copy.deepcopy(self.order)
        del item['goodsDetail'][0]['customerTotal']
        item['tradeStatus']=12
        rows,_=self.collect([[item]],1)
        j.import_window(self.db,rows,True)
        self.assertIsNone(self.db.execute('SELECT retail_cents FROM tr_orders').fetchone()[0])
        item['tradeStatus']=52
        rows,_=self.collect([[item]],1)
        bad=dict(rows[0],sku='unavailable',source_id='new-id',line_no='new')
        with self.assertRaises(j.SyncError):
            j.import_window(self.db,rows+[bad],True)
        self.assertEqual(self.db.execute('SELECT status FROM tr_orders').fetchone()[0],'待发货')
        self.assertEqual(j.import_window(self.db,rows,True)['updated'],1)
        rows[0]['status']='已取消'
        with self.assertRaises(j.SyncError):
            j.import_window(self.db,rows,True)

    def test_previously_imported_order_line_disappearing_rejects_window(self):
        revised=copy.deepcopy(self.order)
        revised['goodsDetail'].append(dict(revised['goodsDetail'][0],subTradeId='second-line'))
        first,_=self.collect([[revised]],1)
        j.import_window(self.db,first,True)
        fewer,_=self.collect([[self.order]],1)
        with self.assertRaises(j.SyncError):
            j.import_window(self.db,fewer,True)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM tr_orders').fetchone()[0],2)

    def test_unmatched_data_is_never_dropped_or_rounded(self):
        for alt in [dict(self.order,tradeStatus=130),dict(self.order,shopId='ZZ'),dict(self.order,isDelete=1),
                    dict(self.order,chargeCurrencyCode='USD'),dict(self.order,gmtModified='2026-11-30 12:00:01')]:
            with self.assertRaises(j.SyncError):
                self.collect([[alt]],1)
        with self.assertRaises(j.SyncError):
            j.yuan_cents('0.019',10**14)
        fractional=copy.deepcopy(self.order)
        fractional['goodsDetail'][0]['customerTotal']='10.00'
        exact,_=self.collect([[fractional]],1)
        self.assertEqual(exact[0]['retail_total_cents'],1000)
        self.assertNotIn('retail_cents',exact[0])
        j.import_window(self.db,exact,True)
        self.assertEqual(self.db.execute('SELECT net_sales_cents FROM tr_lines').fetchone()[0],1000)
        for pages,count in [([[self.order],[self.order]],2),([[self.order],[]],2)]:
            with self.assertRaises(j.SyncError):
                self.collect(pages,count)
        with self.assertRaises(j.SyncError):
            j.collect(self.config,START,END,1,lambda request: {'code':'401','message':'sensitive'})

    def test_cli_has_only_fixed_read_method_and_redacts_output(self):
        with patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'{"code":0}',b'')) as run:
            self.assertEqual(j.read_page('my-cli',{'pageIndex':0})['code'],0)
            self.assertEqual(run.call_args.args[0][:5],['my-cli','api','call','--method','oms.trade.fullinfoget'])
            self.assertFalse(run.call_args.kwargs.get('shell',False))
        with patch.object(subprocess,'run',return_value=subprocess.CompletedProcess([],1,b'',b'SECRET-CUSTOMER')):
            with self.assertRaises(j.SyncError) as err:
                j.read_page('my-cli',{})
            self.assertNotIn('SECRET',str(err.exception))
