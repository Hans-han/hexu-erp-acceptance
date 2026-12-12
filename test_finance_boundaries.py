"""Real WSGI sessions with private, per-test WAL databases."""
from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

import server
from test_server import Browser


class ApprovalBoundaries(unittest.TestCase):
    route = '/api/finance-control'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, ERP_DEMO='1', ERP_DB=tmp.name+'/qa.sqlite3')
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.admin = Browser()
        self.assertEqual(self.admin.call('/api/login',dict(demo=True),host='localhost')[0],200)
        self.db = server.connect()
        self.addCleanup(self.db.close)
        item = dict(sku='A',name='茶',warehouse='品牌仓',kind='代发',
                    retail_cents=9900,supply_cents=7000,cost_cents=5000)
        self.post('/api/trade/groups',dict(code='G1',name='团',client='客户甲',brand='品牌甲',
                  starts_on='2025-11-01',ends_on='2025-11-30',mechanism='含税包邮',items=[item]))
        self.order = dict(source_id='qa1',order_no='00',line_no='1',group_code='G1',
                          sku='A',ordered_on='2025-11-28',qty=10,retail_cents=None)

    def post(self, path, data, user=None, status=200):
        result, body = (user or self.admin).call(path,data)
        self.assertEqual(result,status,body)
        return body

    def finance(self, name):
        person = Browser()
        credentials = dict(username=name,password='Local-test-only-123')
        self.post('/api/staff/credentials',dict(operation='create',**credentials))
        self.post('/api/staff',dict(username=name,role='finance'))
        self.post('/api/login',credentials,person)
        return person

    def test_backdated_cancellation_and_reimport(self):
        order = dict(self.order,status='待发货',retail_cents=10000)
        line = self.post('/api/trade/orders',order)['id']
        self.post(self.route,dict(action='close',through='2025-11-30',reason='月末关账'))
        change = dict(order_id=line,status='已取消',occurred_on='2025-11-29')
        for path,body in [('/api/trade/status',change),
                          ('/api/trade/orders',dict(order,status='已取消',status_on='2025-11-30'))]:
            self.assertIn('会计期间已关闭',self.post(path,body,status=409)['error'])
        self.assertEqual(tuple(self.db.execute('SELECT status,net_sales_cents FROM tr_lines WHERE id=?',
                                               (line,)).fetchone()),('待发货',100000))
        self.assertTrue(self.post('/api/trade/orders',order)['duplicate'])
        self.assertTrue(self.post('/api/trade/status',dict(change,occurred_on='2025-12-01',status='已发货'))['updated'])

    def test_retail_price_with_refund_web_and_import(self):
        maker = self.finance('经办')
        ids = []
        for i in (1,2):
            line = self.post('/api/trade/orders',dict(self.order,source_id=f'qa{i}',order_no=f'00{i}'))['id']
            refund = self.post('/api/trade/refunds',dict(source_id=f'R{i}',order_id=line,
                               occurred_on='2025-12-01',qty=2))['id']
            ids.append((line,refund))
        self.post(self.route,dict(action='enable',reason='复核'))
        fields = dict(order_id=ids[0][0],retail_cents=10000,refund_amounts={str(ids[0][1]):19500})
        raw = 'order_source_id,retail_total_cents,refund_amounts\nqa2,100000,"{""R2"":19500}"\n'
        with self.assertRaisesRegex(ValueError,'双人审批'):
            server.jobs.import_rows(self.db,'retail',raw)
        pending = [self.post('/api/trade/retail-price',fields,maker),
                   self.post('/api/jobs/import',dict(kind='retail',text=raw),maker)]
        self.assertEqual(len(self.admin.call(self.route)[1]['pending']),2)
        for request,(line,refund) in zip(pending,ids):
            self.assertIsNone(self.db.execute('SELECT retail_amount FROM tr_refunds WHERE id=?',(refund,)).fetchone()[0])
            self.post(self.route,dict(action='approve',reason='核对',id=request['pending_approval']))
            self.assertEqual(self.db.execute('SELECT retail_amount FROM tr_refunds WHERE id=?',(refund,)).fetchone()[0],19500)
            self.assertEqual(self.db.execute('SELECT net_sales_cents FROM tr_lines WHERE id=?',(line,)).fetchone()[0],80500)

    def test_concurrent_approval_exactly_once(self):
        maker = self.finance('经办')
        other = self.finance('第二复核人')
        self.post(self.route,dict(action='enable',reason='复核'))
        rid = self.post('/api/ads/deposits',dict(ref='qa-bank',client='客户甲',
                        received_on='2025-12-01',amount=12345),maker)['pending_approval']
        barrier = Barrier(2,timeout=10)
        def approve(user):
            barrier.wait()
            return user.call(self.route,dict(action='approve',id=rid,reason='复核银行回单'))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(pool.map(approve,(self.admin,other)))
        self.assertEqual([status for status,_ in results],[200,400],results)
        self.assertIn('已处理',results[1][1]['error'])
        self.assertEqual(tuple(self.db.execute("SELECT COUNT(*),SUM(amount) FROM customer_deposits WHERE ref='qa-bank'").fetchone()),(1,12345))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM erp_audit WHERE action LIKE ?",
                                         (f'财务复核 #{rid} approved %',)).fetchone()[0],1)
