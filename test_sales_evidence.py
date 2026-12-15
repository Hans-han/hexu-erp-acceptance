"""Isolated sales readback. No credentials or upstream requests."""
import datetime as dt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import order_snapshot as snap
from sales_evidence import read
from test_order_reader import START, END, sample, reply


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        clock = patch.object(snap, '_now', return_value=dt.datetime(2026,12,14,16))
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'events.sqlite3'

    def write(self, orders):
        report = snap.collect(START,END,lambda params:reply(orders,totalResults=len(orders)))
        snap.publish(self.path, report)

    def query(self, **params):
        return read(self.path, dict(dict(source='jackyun',view='evidence'),**params))

    def test_order_dedup_grouping_and_drilldown(self):
        first=sample(1)
        first['goodsDetail'].append(dict(subTradeId=2,goodsNo='SKU-20',goodsName='多档风扇',
                                         sellCount='3',customerTotal='2.01'))
        self.write([first,sample(2,tradeStatus=5010),sample(3,tradeStatus=5020),sample(4,tradeStatus=5030),
                    sample(5,tradeStatus='unknown'),sample(6,isDelete=1)])
        all_rows=self.query()
        self.assertEqual(all_rows['summary'],dict(orders=5,lines=6,qty=13,amount_cents=9346,unknown_amounts=0))
        self.assertEqual(all_rows['completed'],dict(orders=1,lines=2,qty=5,amount_cents=2030,unknown_amounts=0))
        self.assertEqual(all_rows['cancelled']['orders'],3)
        self.assertEqual(all_rows['excluded_orders'],1)
        self.assertEqual(self.query(scope='cancelled')['summary']['amount_cents'],5487)
        self.assertEqual(self.query(scope='other')['summary']['orders'],1)
        self.assertEqual(self.query(scope='completed')['summary'],all_rows['completed'])
        self.assertEqual(self.query(q='ＳＫＵ-２０')['summary']['qty'],3)
        self.assertEqual(self.query(q='多档')['summary']['amount_cents'],201)
        self.assertEqual(self.query(q='%')['summary']['orders'],0)
        for group in ['status','product']:
            head=self.query(group=group)
            for row in head['rows']:
                detail=self.query(group=group, detail=row['id'])
                self.assertEqual(detail['total'],row['lines'])
                self.assertEqual(detail['summary']['orders'],row['orders'])
                self.assertEqual(sum(r['qty'] for r in detail['rows']),row['qty'])
                self.assertTrue(all(set(i)==set(snap.COLUMNS)-{'line_id'} for i in detail['rows']))
                self.assertNotIn('PRIVATE',str(detail))
                self.assertEqual(self.query(group=group,q='无此记录',detail=row['id'])['total'],0)

    def test_amount_coverage_unknown_status_zero_and_missing_goods_no(self):
        first=sample(1,chargeCurrencyCode='USD')
        second=sample(2,tradeStatus=4122)
        del second['goodsDetail'][0]['goodsNo']
        second['goodsDetail'][0]['customerTotal']='0'
        self.write([first,second])
        data=self.query(group='product')
        self.assertIsNone(data['summary']['amount_cents'])
        self.assertEqual(data['summary']['unknown_amounts'],1)
        self.assertEqual(data['cancelled']['orders'],0)
        self.assertEqual(len(data['rows']),2)
        self.assertEqual(self.query(scope='other')['summary']['amount_cents'],0)
        self.assertEqual(self.query(q='JK-00002')['summary']['amount_cents'],0)

    def test_stable_paging_summary_and_details(self):
        orders=[sample(i) for i in range(58)]
        for i,order in enumerate(orders):
            order['goodsDetail'][0]['goodsName']=f'商品{i:03d}'
        self.write(orders)
        page=self.query(group='product')
        more=self.query(group='product',offset='50')
        self.assertEqual(page['next_offset'],50)
        self.assertIsNone(more['next_offset'])
        self.assertEqual(len({r['id'] for r in page['rows']+more['rows']}),58)
        self.assertEqual(page['summary'],more['summary'])
        group=self.query()['rows'][0]
        rows=self.query(detail=group['id'])['rows']+self.query(detail=group['id'],offset=50)['rows']
        self.assertEqual(len({r['order_no'] for r in rows}),58)

    def test_empty_stale_invalid_and_unavailable(self):
        self.assertEqual(self.query()['state'],'unavailable')
        self.write([])
        self.assertEqual(self.query()['state'],'ready')
        self.assertEqual(self.query()['total'],0)
        for invalid in [dict(group='sku'),dict(scope='bogus'),dict(view=''),dict(source='erp'),
                        dict(offset='1.9'),dict(offset=True),dict(offset=-1),dict(offset=100001),
                        dict(detail='x'),dict(extra=1),dict(q='\n'),dict(q='x'*101)]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.query(**invalid)
        self.clock.return_value=dt.datetime(2026,12,15,15,0,1)
        self.assertEqual(self.query()['state'],'stale')
        self.path.write_bytes(b'PRIVATE')
        self.assertEqual(self.query()['state'],'error')
        self.assertNotIn('PRIVATE',str(self.query()))

    def test_order_date_and_keyword_align_with_sales_detail(self):
        first = sample(1, tradeTime='2026-12-13 23:59:59')
        first['goodsDetail'].append(dict(subTradeId=2,goodsNo='SKU-20',goodsName='手持风扇',
                                           sellCount='1',customerTotal='1.25'))
        self.write([first,sample(2,tradeStatus=5010),sample(3,tradeTime='2026-12-14 00:00:00'),
                    sample(4,tradeTime='2026-12-14 00:00:00',tradeStatus=5010)])
        cutoff = '2026-12-13'
        snapshot = self.query(until=cutoff)
        self.assertEqual(snapshot['completed']['orders'],1)
        self.assertEqual(snapshot['cancelled']['orders'],1)
        self.assertEqual((snapshot['summary']['lines'],snapshot['summary']['orders']),(3,2))
        for q in ['', 'ＳＫＵ-２０','JK-00002','风扇','JK-00003']:
            page = snap.page(self.path,q=q,until=cutoff)
            summary = self.query(q=q,until=cutoff)['summary']
            self.assertEqual((page['total'],page['order_count']),(summary['lines'],summary['orders']))
        for group in snapshot['rows']:
            detail = self.query(until=cutoff,detail=group['id'])
            self.assertEqual(detail['total'],group['lines'])
            self.assertTrue(all(row['ordered_at'][:10] <= cutoff for row in detail['rows']))
        for value in ['', 1, '2026-03-00','2026-12-1']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.query(until=value)
