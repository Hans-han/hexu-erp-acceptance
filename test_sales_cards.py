"""Exercise local sales cards with synthetic data and no network access."""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import business_query
import order_snapshot
import trade
from test_order_reader import sample, reply, START, END


class SalesCards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / 'sales.sqlite3'
        env = patch.dict(os.environ, ERP_AGENT_READER='reader', ERP_AGENT_FILE='synthetic',
                         ERP_JKY_ORDERS_FILE=str(self.file))
        env.start()
        self.addCleanup(env.stop)
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        trade.init(self.db)
        head = sample(1, tradeNo='ORD-101')
        head['goodsDetail'] = [dict(head['goodsDetail'][0], subTradeId=i) for i in range(9)]
        report = order_snapshot.collect(START, END, lambda _: reply([head, sample(2, tradeNo='ORD-1019')]))
        order_snapshot.publish(self.file, report)

    def query(self, number=None, offset=0, role='viewer', name='reader', demo=False, scoped=False):
        q = dict(tool='get_overview', args={}) if number is None else dict(tool='find_order', args={'order_no':number})
        answer, detail = business_query.run(self.db, dict(role=role, name=name, ad_scoped=scoped),
                                            demo, 'distribution', dict(q, offset=offset))
        return answer, detail['card']

    def test_overview_sources_are_separate(self):
        answer, card = self.query()
        self.assertIn('吉客云只读销售单 2 单', answer)
        self.assertEqual(card['metrics'][:2], [['ERP 台账累计订单','0 单'],['吉客云只读销售单','2 单']])
        self.assertIn(END, card['note'])
        self.assertEqual(card['rows'], [])
        self.assertEqual(self.db.execute('SELECT count(*) FROM tr_orders').fetchone()[0], 0)

    def test_exact_only_and_pagination(self):
        for part in ('ORD-10', 'SKU-10', '%'):
            self.assertFalse(self.query(part)[1]['rows'])
        for offset, size in ((0,8), (8,1)):
            answer, card = self.query('ORD-101', offset, role='admin', name='owner')
            self.assertIn('9 行', answer)
            self.assertEqual(len(card['rows']), size)
            self.assertEqual(card['total'], 9)
            self.assertTrue(all(r['order_no']=='ORD-101' and 'line_id' not in r for r in card['rows']))
            self.assertNotIn('PRIVATE', str(card))

    def test_permission_and_erp_priority(self):
        with patch('sales_cards._read', side_effect=AssertionError('forbidden read')):
            for number in (None, 'ORD-101'):
                for options in [dict(demo=True),dict(role='admin',demo=True),dict(role='operations'),dict(name='ordinary')]:
                    self.assertNotIn('吉客云', str(self.query(number, **options)))
                with self.assertRaises(ValueError):
                    self.query(number, role='admin', scoped=True)
            trade.create_group(self.db,dict(code='G',name='茶',client='客户',brand='品牌',starts_on='2026-12-01',
                                          ends_on='2026-12-31',items=[dict(sku='T',name='茶',warehouse='仓',
                                          supply_cents=100,cost_cents=50,retail_cents=130)]))
            trade.enter_order(self.db,dict(source_id='s',order_no='ORD-101',group_code='G',sku='T',
                                           ordered_on='2026-12-10',qty=1))
            for offset in (0,8):
                self.assertEqual(self.query('ORD-101',offset)[1]['source'],'ERP 分销台账')

    def test_unavailable_is_not_zero(self):
        self.file.write_bytes(b'PRIVATE')
        answer, card = self.query()
        self.assertIn('暂不可用', answer)
        self.assertNotIn('PRIVATE', str(card))
        self.assertNotIn('吉客云', str(card['metrics']))
