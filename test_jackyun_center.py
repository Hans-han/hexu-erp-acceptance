"""No vendor requests: only synthetic CLI replies and an in-memory ERP."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

import jackyun_center as center
import jobs
import supplier
import trade


DAY = '2026-12-01'
KEY = '{"app_key":"synthetic-key","app_secret":"synthetic-secret"}'


def example(name):
    return json.loads(Path(__file__).with_name(name+'.example.json').read_text(encoding='utf8'))


def reply(data):
    return subprocess.CompletedProcess([],0,json.dumps(data).encode(),b'')


class JackyunCenter(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        trade.init(self.db)
        jobs.init(self.db)
        supplier.init(self.db)
        warehouse = example('stock')
        self.stock = dict(channel='stock',mapping=warehouse)
        item = warehouse['items'][0]
        trade.create_group(self.db,dict(code='G',name='试点',client='下游',brand=item['owner'],
            starts_on=DAY,ends_on=DAY,items=[dict(sku=item['sku'],name='茶',kind='代发',
                warehouse=item['warehouse'],supply_cents=700,cost_cents=500,retail_cents=1300)]))
        self.db.commit()
        mapping = example('mapping')
        mapping.update(tenant='TEST',groups={'A':{'ref':'G'}},statuses={'52':'已发货'},
                       status_dates={'52':'consignTime'},warehouses={'1':item['warehouse']})
        self.sales = dict(channel='jackyun',mapping=mapping)
        self.row = dict(tradeId='1',tradeNo='SO',tradeTime=DAY+' 10:00:00',consignTime=DAY+' 10:10:00',
            gmtModified=DAY+' 10:12:00',tradeStatus=52,shopId='A',tradeOrderColumnExt={'customizeTradeColumn1':'ref'},
            warehouseCode=1,isDelete=False,chargeCurrencyCode='CNY',
            goodsDetail=[dict(subTradeId='L',goodsNo=item['sku'],sellCount=3,customerTotal='27.03')])
        self.stock_row = dict(warehouseCode=item['warehouseCode'],skuBarcode=item['skuBarcode'],useQuantity=0,currentQuantity=25)
        env = patch.dict(os.environ, {'ERP_JKY_CLI':sys.executable,'ERP_ADMIN_PASSWORD':'private',
                                      'app_key':'operator','app_secret':'operator-secret'},clear=True)
        env.start()
        self.addCleanup(env.stop)
        cli = patch.object(center.subprocess,'run')
        self.call = cli.start()
        self.addCleanup(cli.stop)

    def execute(self, cfg, action='test', secret=KEY):
        result = center.run(self.db, cfg, secret, action, DAY)
        self.assertNotIn('synthetic', json.dumps(result))
        self.assertFalse(self.db.in_transaction)
        return result

    def sales_page(self, rows, total=None):
        return reply({'code':200,'result':{'data':{'trades':rows,'totalResults':len(rows) if total is None else total}}})

    def test_one_page_and_child_only_credentials(self):
        self.call.return_value = self.sales_page([self.row], 500)
        stats = self.execute(self.sales)
        self.assertEqual((stats['requests'],stats['read'],stats['applied']),(1,1,False))
        self.assertEqual(self.call.call_count,1)
        args,opts = self.call.call_args
        self.assertEqual(args[0][:5], [sys.executable,'api','call','--method','oms.trade.fullinfoget'])
        self.assertNotIn('synthetic',str(args))
        self.assertNotIn('ERP_ADMIN_PASSWORD',opts['env'])
        self.assertEqual(opts['env']['app_secret'],'synthetic-secret')
        self.assertEqual(os.getenv('app_secret'),'operator-secret')
        params = json.loads(args[0][-1])
        self.assertEqual(params['startModified'],DAY+' 00:00:00')
        self.assertEqual(params['endModified'],DAY+' 23:59:59')
        self.execute(self.sales,secret='')
        self.assertEqual(self.call.call_args.kwargs['env']['app_secret'],'operator-secret')
        self.assertEqual(self.db.execute('SELECT count(*) FROM tr_orders').fetchone()[0],0)

    def test_sales_missing_total_stops_even_with_cursor(self):
        self.call.return_value = reply({'code':200,'result':{'data':{'trades':[self.row],'scrollId':'x'}}})
        for action in ('test','preview','sync'):
            with self.subTest(action=action), self.assertRaisesRegex(center.CenterError,'缺少分页总数'):
                self.execute(self.sales,action)
        self.assertEqual(self.call.call_count,3)
        self.assertFalse(self.db.in_transaction)
        self.assertFalse(self.db.execute('SELECT id FROM tr_orders').fetchall())

    def test_sales_preview_post_retry_and_bad_row_rollback(self):
        self.call.return_value = self.sales_page([self.row])
        self.assertEqual(self.execute(self.sales,'preview')['inserted'],1)
        self.assertFalse(self.db.execute('SELECT id FROM tr_orders').fetchall())
        bad = dict(self.row,tradeId='2',tradeNo='BAD',
                   goodsDetail=[dict(self.row['goodsDetail'][0],goodsNo='UNKNOWN')])
        self.call.return_value = self.sales_page([self.row,bad])
        with self.assertRaises(center.CenterError):
            self.execute(self.sales,'sync')
        self.assertFalse(self.db.in_transaction)
        self.assertFalse(self.db.execute('SELECT id FROM tr_orders').fetchall())
        self.call.return_value = self.sales_page([self.row])
        self.assertEqual(self.execute(self.sales,'sync')['inserted'],1)
        self.assertEqual(self.execute(self.sales,'sync')['unchanged'],1)
        self.assertEqual(tuple(self.db.execute('SELECT ar_cents,ap_cents,net_sales_cents FROM tr_lines').fetchone()),
                         (2100,1500,2703))

    def test_stock_probe_requires_unique_exact_usable_record(self):
        for rows in ([],[self.stock_row]*2,[dict(self.stock_row,warehouseCode='wrong')],
                     [dict(self.stock_row,useQuantity=None)]):
            self.call.return_value = reply({'code':200,'result':{'data':{'goodsStockQuantity':rows}}})
            with self.assertRaises(center.CenterError):
                self.execute(self.stock)
        self.assertEqual(self.call.call_count,4)
        self.assertFalse(self.db.execute('SELECT ref FROM job_stock_snapshots').fetchall())

    def test_stock_live_zero_and_path_fallback(self):
        del os.environ['ERP_JKY_CLI']
        self.call.return_value = reply({'code':200,'result':{'data':{'goodsStockQuantity':[self.stock_row]}}})
        with patch.object(center.shutil,'which',return_value=sys.executable):
            self.assertEqual(self.execute(self.stock)['read'],1)
            self.assertEqual(self.call.call_count,1)
            self.assertEqual(self.execute(self.stock,'preview')['inserted'],1)
            self.assertFalse(self.db.execute('SELECT ref FROM job_stock_snapshots').fetchall())
            self.assertTrue(self.execute(self.stock,'sync')['applied'])
        self.assertEqual(self.call.call_args.args[0][4],'erp.stockquantity.get')
        self.assertEqual(self.db.execute('SELECT quantity FROM job_stock_snapshots').fetchone()[0],0)

    def test_supplier_preview_and_idempotency(self):
        source = dict(mode='balances',method='fin-fbs.unitbalance.get',unit='yuan',brands={'1':'甲'},
          fields=dict(brand='vendor',as_of='date',balance='amount',revision='change'),
          currency={'fixed':'CNY'},scope={'side':['AP']},
          request=dict(end='cutoff',page='page',size='size',date_format='date'),
          response=dict(code='ok',success='1',total='total',records='rows'))
        config = dict(channel='supplier',mapping=dict(tenant='T',sources=[source]))
        self.call.return_value = reply(dict(ok='1',total=1,rows=[dict(vendor='1',date=DAY,side='AP',change=1,amount='24.50')]))
        self.assertEqual(self.execute(config,'preview')['inserted'],1)
        self.assertFalse(self.db.execute('SELECT * FROM sp_balances').fetchall())
        self.assertEqual(self.execute(config,'sync')['inserted'],1)
        self.assertEqual(self.execute(config,'sync')['unchanged'],1)
        self.assertEqual(self.db.execute('SELECT amount FROM sp_balances').fetchone()[0],2450)
        self.assertEqual(self.call.call_args.args[0][4],'fin-fbs.unitbalance.get')

    def test_error_redaction(self):
        for result in [subprocess.CompletedProcess([],1,b'private-reply',b'private-reply'),
                       subprocess.CompletedProcess([],0,b'private-reply',b''),
                       reply({'code':401,'message':'private-reply'}),subprocess.TimeoutExpired('private-reply',5)]:
            self.call.side_effect = [result]
            with self.assertRaises(center.CenterError) as err:
                self.execute(self.sales)
            self.assertNotIn('private-reply', str(err.exception))
            self.assertNotIn('synthetic-secret', str(err.exception))

    def test_reject_unsafe_configuration_before_call(self):
        for config in (dict(self.sales,cli='/tmp/other'),dict(self.sales,channel='other'),
                       dict(self.sales,mapping=dict(self.sales['mapping'],token='secret')),
                       dict(self.sales,mapping=dict(self.sales['mapping'],tenant='https://example.org')),
                       dict(self.stock,mapping=dict(self.stock['mapping'],tenant='../../path'))):
            with self.assertRaises(center.CenterError):
                self.execute(config)
        for secret in ('raw credential','{"app_secret":"abc"}','{"app_key":"x","app_secret":"y","PATH":"other"}'):
            with self.assertRaises(center.CenterError):
                self.execute(self.sales,secret=secret)
        os.environ['ERP_JKY_CLI'] = '../jky-cli'
        with self.assertRaises(center.CenterError):
            self.execute(self.sales)
        self.call.assert_not_called()

    def test_never_rollback_callers_transaction(self):
        self.db.execute('BEGIN')
        with self.assertRaises(center.CenterError):
            self.execute(self.sales,'sync')
        self.assertTrue(self.db.in_transaction)
        self.call.assert_not_called()
