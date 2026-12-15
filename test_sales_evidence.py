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

    def test_separate_sales_line_and_terminal_amounts(self):
        first=sample(1, totalFee=120, payment=145, receivedTotal=23, realFee=147)
        regular=first['goodsDetail'][0]
        regular.update(sellTotal='109.58',customerTotal=0,shareFavourableAfterFee='94.50',
                       isGift=0,isPlatGift='0',sellPrice='99',divideSellTotal=8)
        first['goodsDetail'].append(dict(regular,subTradeId=2,sellTotal=0,shareFavourableAfterFee=0,
                                         customerTotal=0,isGift='1'))
        self.write([first])
        page=snap.page(self.path,until='2026-12-14')
        self.assertEqual(page['sales_coverage'],dict(zero_sales=1,unknown_sales=0,
            terminal_zero_with_sale=1,zero_gifts=1,unknown_allocated=0))
        rows=page['rows']
        main,gift=sorted(rows,key=lambda row:row['gift'])
        self.assertEqual((main['sale_cents'],main['allocated_cents'],main['amount_cents']),(10958,9450,0))
        self.assertEqual((gift['sale_cents'],gift['gift']), (0,1))
        data=self.query()
        totals=data['summary']
        self.assertEqual((totals['orders'],totals['lines'],totals['gift_lines'],totals['zero_sales']),(1,2,1,1))
        self.assertEqual((totals['sale_cents'],totals['allocated_cents'],totals['amount_cents']),(10958,9450,0))
        group=data['rows'][0]
        detail=self.query(detail=group['id'])
        self.assertEqual(detail['summary'],totals)
        self.assertEqual(detail['rows'],[{k:v for k,v in row.items() if k!='line_id'} for row in rows])

    def test_incomplete_sales_amounts_are_never_filled_from_other_fields(self):
        a,b,c=sample(1),sample(2),sample(3)
        a['goodsDetail'][0].update(sellTotal=0,shareFavourableAfterFee=4,isGift=0,isPlatGift=1)
        b['goodsDetail'][0].update(sellTotal='1.123',shareFavourableAfterFee=0,isGift=None)
        c['goodsDetail'][0].update(shareFavourableAfterFee='2.50')
        self.write([a,b,c])
        combined=self.query()['summary']
        self.assertEqual((combined['unknown_sales'],combined['sale_cents']), (2,None))
        self.assertEqual((combined['unknown_allocated'],combined['allocated_cents']), (0,650))
        self.assertEqual((combined['unknown_amounts'],combined['amount_cents']), (0,5487))
        self.assertEqual((combined['gift_lines'],combined['unknown_gifts']), (1,2))
        b['chargeCurrencyCode']='USD'
        self.write([b])
        for key in ('sale_cents','allocated_cents','amount_cents'):
            self.assertIsNone(self.query()['summary'][key])

    def test_legacy_snapshot_requires_fresh_data_for_sales_totals(self):
        import sqlite3
        self.write([sample(1)])
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE snapshot SET format='jackyun.sales.window.v1'")
            db.execute('ALTER TABLE lines RENAME TO current_lines')
            db.execute('CREATE TABLE lines AS SELECT line_id,order_no,sku,goods_name,ordered_at,status,qty,amount_cents,words FROM current_lines')
        item=snap.page(self.path)['rows'][0]
        self.assertEqual(item['amount_cents'],1829)
        self.assertIsNone(item['sale_cents'])
        self.assertIsNone(item['allocated_cents'])
        summary=self.query()['summary']
        self.assertEqual(summary['unknown_sales'],1)
        self.assertIsNone(summary['sale_cents'])
        self.assertIsNone(summary['allocated_cents'])

    def test_order_dedup_grouping_and_drilldown(self):
        first=sample(1)
        first['goodsDetail'].append(dict(subTradeId=2,goodsNo='SKU-20',goodsName='多档风扇',
                                         sellCount='3',customerTotal='2.01'))
        self.write([first,sample(2,tradeStatus=5010),sample(3,tradeStatus=5020),sample(4,tradeStatus=5030),
                    sample(5,tradeStatus='unknown'),sample(6,isDelete=1)])
        all_rows=self.query()
        self.assertEqual(all_rows['summary'],dict(orders=5,lines=6,qty=13,amount_cents=9346,unknown_amounts=0,
            sale_cents=None,allocated_cents=None,unknown_sales=6,unknown_allocated=6,gift_lines=0,unknown_gifts=6,zero_sales=0))
        self.assertEqual(all_rows['completed'],dict(orders=1,lines=2,qty=5,amount_cents=2030,unknown_amounts=0,
            sale_cents=None,allocated_cents=None,unknown_sales=2,unknown_allocated=2,gift_lines=0,unknown_gifts=2,zero_sales=0))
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
