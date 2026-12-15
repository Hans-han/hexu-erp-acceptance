"""Only local, manufactured sales records. No CLI, database credentials or ERP writes."""
import datetime as dt
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import order_snapshot as snap


START = '2026-12-12 00:00:00'
END = '2026-12-14 15:00:00'


def sample(i, **changes):
    row = dict(tradeId=i, tradeNo=f'JK-{i:05d}', tradeTime=START, gmtModified=END,
               shopId='shop1', chargeCurrencyCode='CNY', tradeStatus=9090, isDelete=0,
               customerName='PRIVATE-CUSTOMER', mobile='PRIVATE-MOBILE', address='PRIVATE-ADDRESS',
               goodsDetail=[dict(subTradeId=1, goodsNo='SKU-10', goodsName='静音风扇',
                                 sellCount='2.000', customerTotal=Decimal('18.29'), memo='PRIVATE-MEMO')])
    row.update(changes)
    return row


def reply(rows, **meta):
    return dict(code=200, result=dict(data=dict(trades=rows, **meta)))


class OrderReaderTests(unittest.TestCase):
    def setUp(self):
        clock = patch.object(snap, '_now', return_value=dt.datetime(2026, 12, 14, 16))
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'sales.sqlite3'
        self.requests = []

    def collect(self, *pages, **options):
        def fetch(request):
            self.requests.append(request)
            return pages[request['pageIndex']]
        return snap.collect(START, END, fetch, **options)

    def test_no_total_same_cursor_short_page_and_projection(self):
        report = self.collect(reply([sample(1), sample(2)], scrollId='cursor'),
                              reply([sample(3), sample(4)], scrollId='cursor'),
                              reply([sample(5)]), page_size=2, shop_ids=['shop1'])
        self.assertEqual([r['scrollId'] for r in self.requests], ['', 'cursor', 'cursor'])
        self.assertEqual(len(report['rows']), 5)
        self.assertEqual(report['rows'][0]['amount_cents'], 1829)
        self.assertEqual(report['rows'][0]['qty'], 2)
        self.assertEqual(set(report['rows'][0]), set(snap.COLUMNS))
        self.assertNotIn('PRIVATE', str(report))
        for r in self.requests:
            self.assertEqual(r['hasTotal'], 1)
            self.assertEqual(r['shopIds'], 'shop1')
            self.assertEqual(set(r['fields'].split(',')), set(snap.FIELDS) | {'shopId'})
            requested=set(r['fields'].split(','))
            self.assertTrue({'goodsDetail.customerTotal','goodsDetail.sellTotal',
                             'goodsDetail.shareFavourableAfterFee','goodsDetail.isGift',
                             'goodsDetail.isPlatGift'} <= requested)
            self.assertFalse({'payment','realFee','totalFee','goodsDetail.divideSellTotal'} & requested)
            self.assertNotRegex(r['fields'], r'customerName|receiver|mobile|address|phone|memo')
        snap.publish(self.path, report)
        self.assertNotIn(b'PRIVATE', self.path.read_bytes())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(snap.page(self.path)['rows'], report['rows'])

    def test_line_amount_coverage_filtered_before_pagination(self):
        rows = [sample(i) for i in range(53)]
        for i, raw in enumerate(rows):
            raw['goodsDetail'][0].update(sellTotal='10.00', shareFavourableAfterFee=0,
                                           customerTotal=0, isGift=0, isPlatGift=0)
        rows[-1]['goodsDetail'][0].update(sellTotal=0, isGift=1, shareFavourableAfterFee=None)
        rows[-2]['goodsDetail'][0].update(sellTotal=False, isGift=True, isPlatGift='unknown')
        snap.publish(self.path,self.collect(reply(rows)))
        first=snap.page(self.path,until='2026-12-14')
        last=snap.page(self.path,offset=50,until='2026-12-14')
        self.assertEqual(first['sales_coverage'],last['sales_coverage'])
        self.assertEqual(first['sales_coverage'],dict(zero_sales=1,unknown_sales=1,
            terminal_zero_with_sale=51,zero_gifts=1,unknown_allocated=1))
        self.assertIsNone(last['rows'][1]['gift'])
        self.assertEqual(snap.page(self.path, q="JK-00052",until='2026-12-14')['sales_coverage']['terminal_zero_with_sale'],0)
        self.assertEqual(snap.page(self.path,until='2026-12-11')['sales_coverage']['zero_sales'],0)

    def test_full_page_at_hard_cap_must_confirm_eof(self):
        with patch.object(snap, 'MAX_ORDERS', 2):
            head = reply([sample(1), sample(2)], scrollId='next')
            report = self.collect(head, reply([]), page_size=2)
            self.assertEqual(len(report['rows']), 2)
            self.assertEqual(len(self.requests), 2)
            with self.assertRaises(ValueError):
                self.collect(head, reply([sample(3)]), page_size=2)

    def test_incomplete_duplicate_outside_scope_and_invalid_windows_block_publication(self):
        head = reply([sample(1)], scrollId='next')
        for pages in [
            [reply([sample(1)])],
            [head, head],
            [reply([sample(1)], totalResults=2, scrollId='next'), reply([],totalResults=2)],
            [reply([sample(1)], totalResults=2, scrollId='next'), reply([sample(2)],totalResults=3)],
            [reply([sample(1, shopId='shop2')], totalResults=1)],
            [reply([sample(1, gmtModified='2026-12-14 15:00:01')], totalResults=1)],
            [reply([sample(1, goodsDetail=sample(1)['goodsDetail']*2)], totalResults=1)],
            [dict(code=500, message='PRIVATE-ERROR')],
        ]:
            with self.assertRaises(ValueError) as error:
                self.collect(*pages, page_size=1, shop_ids=['shop1'])
            self.assertNotIn('PRIVATE', str(error.exception))
        for start, end in [(END,START), (START,'2026-12-14 16:01:00'), ('2026-12-01 15:00:00',END)]:
            with self.assertRaises(ValueError):
                snap.collect(start, end, self.fail)

    def test_deleted_and_unknown_money_do_not_hide_valid_lines(self):
        rows = [sample(i) for i in range(8)]
        for r, amount in zip(rows,[0, None, '0.001', 'NaN', -3]):
            r['goodsDetail'][0]['customerTotal'] = amount
        rows[5]['chargeCurrencyCode'] = 'USD'
        rows[6]['isDelete'] = True
        del rows[7]['isDelete']
        report = self.collect(reply(rows, totalResults=len(rows)))
        snap.publish(self.path, report)
        page = snap.page(self.path)
        self.assertEqual((page['excluded_orders'],page['total']), (2, 6))
        self.assertEqual([r['amount_cents'] for r in page['rows']], [0, None, None, None, None, None])

    def test_missing_optional_sku_and_incomplete_line_in_multi_item_order(self):
        keep, incomplete = sample(1), sample(2)
        del keep['goodsDetail'][0]['goodsNo']
        incomplete['goodsDetail'].append({'goodsName':'另一商品', 'sellCount':1})
        report = self.collect(reply([keep, incomplete, sample(3, goodsDetail=[])]))
        snap.publish(self.path, report)
        data = snap.page(self.path, '静音风扇')
        self.assertEqual((data['excluded_orders'], data['total']), (2, 1))
        self.assertEqual(data['rows'][0]['sku'], '')
        self.assertEqual(data['rows'][0]['order_no'], keep['tradeNo'])

    def test_snapshot_pages_search_staleness_missing_and_malformed(self):
        self.assertEqual(snap.page(None)['state'], 'unavailable')
        self.assertEqual(snap.page(self.path)['state'], 'unavailable')
        report = self.collect(reply([sample(i) for i in range(54)]))
        snap.publish(self.path, report, group_read=True)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
        one = snap.page(self.path)
        two = snap.page(self.path, offset='50')
        self.assertEqual(one['state'], 'ready')
        self.assertEqual((len(one['rows']), one['next_offset'], two['next_offset']), (50, 50, None))
        self.assertEqual(one['rows']+two['rows'], report['rows'])
        for q, count in [('Ｊｋ-０００５１', 1), ('sku', 54), ('静音', 54), ('%', 0), ('_', 0), ('PRIVATE', 0)]:
            self.assertEqual(snap.page(self.path, q)['total'], count)
        for kwargs in [dict(offset='-1'),dict(offset=True),dict(offset='1.0'),dict(offset=100001),
                       dict(q='x'*101),dict(q='bad\nline')]:
            with self.assertRaises(ValueError):
                snap.page(self.path, **kwargs)
        self.clock.return_value = dt.datetime(2026, 12, 15, 15, 0, 1)
        self.assertEqual(snap.page(self.path)['state'], 'stale')
        self.path.write_bytes(b'PRIVATE-ERROR')
        invalid = snap.page(self.path)
        self.assertEqual((invalid['state'],invalid['rows'],invalid['total']), ('error', [], None))
        self.assertNotIn('PRIVATE', str(invalid))

    def test_only_full_valid_window_can_replace_previous_file(self):
        report = self.collect(reply([sample(1)]))
        snap.publish(self.path, report)
        row = report['rows'][0]
        for invalid in [dict(report, address='PRIVATE'), dict(report, rows=[dict(row, mobile='PRIVATE')]),
                        dict(report, rows=[row, row]),dict(report, rows=[dict(row, qty=True)])]:
            with self.assertRaises(ValueError):
                snap.publish(self.path, invalid)
            self.assertEqual(snap.page(self.path)['rows'], report['rows'])
        empty = self.collect(reply([]))
        with patch.object(snap.os, 'replace', side_effect=OSError):
            with self.assertRaises(OSError):
                snap.publish(self.path, empty)
        self.assertEqual(snap.page(self.path)['rows'], report['rows'])
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        snap.publish(self.path, empty)
        self.assertEqual(snap.page(self.path)['total'], 0)

    def test_order_day_filters_before_paging_and_counts_unique_orders(self):
        # Modification time is unchanged. A backdated order still belongs to its original order day.
        rows = [sample(i, tradeTime='2026-12-13 23:59:59') for i in range(52)]
        rows[0]['goodsDetail'].append(dict(subTradeId=2,goodsNo='SKU-20',goodsName='手持风扇',
                                           sellCount='1',customerTotal='1.25'))
        rows.append(sample(90, tradeTime='2026-12-14 00:00:00'))
        rows.append(sample(91, tradeTime='2026-12-01 13:13:13'))
        snap.publish(self.path, self.collect(reply(rows, totalResults=len(rows))))
        self.assertEqual(snap.page(self.path)['total'],55)
        first = snap.page(self.path, until='2026-12-13')
        second = snap.page(self.path, offset=50, until='2026-12-13')
        self.assertEqual((first['total'],first['order_count'],first['next_offset']),(54,53,50))
        self.assertEqual((second['total'],second['order_count'],second['next_offset']),(54,53,None))
        self.assertEqual(len({r['order_no'] for r in first['rows']+second['rows']}),53)
        self.assertEqual(first['rows'][0]['ordered_at'],'2026-12-13 23:59:59')
        self.assertEqual(snap.page(self.path,'ＳＫＵ-２０',until='2026-12-13')['order_count'],1)
        self.assertEqual(snap.page(self.path,'JK-00090',until='2026-12-13')['total'],0)
        self.assertEqual(snap.page(self.path,until='2026-12-01')['order_count'],1)
        self.assertEqual(snap.page(self.path,'%',until='2026-12-13')['total'],0)
        for day in ['',False,'2026-12-1','2026-02-29','2026-12-15 00:00:00','2026-12-14Z']:
            with self.subTest(day=day), self.assertRaises(ValueError):
                snap.page(None,until=day)
