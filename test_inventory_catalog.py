"""Read-only inventory acceptance. Synthetic data only."""
import datetime as dt
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import inventory_catalog as inv
from jackyun_report import load_report, publish


START = '2024-01-04 11:00:00'


def item(i, qty=0, **updates):
    raw = dict(quantityId=i+1, ownerName='测试货主', ownerId='1990000000000000019',
               skuId=str(9900000000000000000+i), warehouseId=str(i%16+1),
               warehouseName=f'测试仓 {i%16+1}', warehouseCode=f'{i%16+1:03d}',
               goodsName=f'测试商品 {i} <标签> & 配件', goodsNo=f'GO-{i:05d}', skuName='组合规格',
               skuBarcode=f'00{i:06d}', unitName='个', useQuantity=qty, currentQuantity='0',
               costPrice='excluded', secret='excluded')
    raw.update(updates)
    return raw


def seed(n=1706, start=START):
    return inv.merge_snapshot(None, dict(start=start, end=start, observed_at=start,
        rows=[item(i, 9-i if i<8 else -1 if i<76 else 0) for i in range(n)]))


def response(rows):
    return dict(code=200, result={'data':{'goodsStockQuantity':rows}})


class CatalogTests(unittest.TestCase):
    def test_snapshot_sanitizes_and_roundtrips(self):
        prev = seed()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'inv.json'
            self.assertTrue(publish(p, prev, group_read=True))
            self.assertEqual(p.stat().st_mode & 0o777, 0o640)
            self.assertNotIn('excluded', p.read_text())
            self.assertEqual(load_report(p), prev)
            self.assertEqual(sum(r['useQuantity']<0 for r in prev['rows']), 68)
            self.assertEqual(len({r['warehouseId'] for r in prev['rows']}), 16)
            with self.assertRaises(ValueError):
                publish(p, dict(prev, rows=prev['rows']*2))
            self.assertEqual(load_report(p), prev)

    def test_optional_fields_and_large_ids(self):
        for cur, expected in [('',None),('16.00',16),(16.0,16),('-0.25','-0.25'),(None,None)]:
            row=inv.normalize(item(8, -7, skuBarcode='', currentQuantity=cur, goodsName='a\nb'))
            self.assertEqual(row['currentQuantity'],expected)
            self.assertEqual(row['skuId'],'9900000000000000008')
            self.assertEqual(row['goodsName'],'a b')
            self.assertEqual(row['useQuantity'],-7)
        for changes in [dict(useQuantity=True),dict(useQuantity=None),dict(useQuantity=0.5),
                        dict(ownerId=None),dict(quantityId=''),dict(currentQuantity='NaN')]:
            with self.assertRaises(ValueError):
                inv.normalize(item(1, **changes))

    def test_full_page_needs_next_page_and_empty_window_preserves_rows(self):
        prev = seed(5)
        calls=[]
        def fetch(params):
            calls.append(params)
            offset=params['pageIndex']*100
            return response([item(i, -5) for i in range(offset, min(offset+100,400))])
        result=inv.refresh(prev, fetch)
        self.assertEqual([q['pageIndex'] for q in calls],list(range(5)))
        self.assertTrue(all(q['gmtModifiedStart']==START for q in calls))
        self.assertEqual(result['changed'],400)
        self.assertEqual(len(result['rows']),400)
        after=inv.refresh(result,lambda q:response([]))
        self.assertGreater(after['end'],result['end'])
        self.assertEqual(after['rows'],result['rows'])
        self.assertEqual(after['changed'],0)
        patch_one=inv.refresh(after,lambda q:response([item(0,0)]))
        self.assertEqual(patch_one['rows'][0]['useQuantity'],0)
        self.assertEqual(patch_one['rows'][1]['useQuantity'],-5)
        self.assertEqual(patch_one['changed'],1)
        self.assertEqual(inv.refresh(patch_one,lambda q:response([item(0,0)]))['changed'],0)

    def test_invalid_batches_never_mutate_prior_snapshot(self):
        prev=seed(3)
        for data in [response([item(0),item(0)]),response([item(1,ownerId='7')]),
                     response([item(0,warehouseId=5)]),response([item(0,unitName='kg')]),
                     response([item(0,quantityId=500)]),response(None),dict(code=500)]:
            with self.assertRaises(ValueError):
                inv.refresh(prev, lambda p:data)
        with patch.object(inv,'MAX_PAGES',2):
            for last in [response([item(100+i) for i in range(100)]),dict(code=403)]:
                with self.assertRaises(ValueError):
                    inv.refresh(prev, lambda p:last if p['pageIndex'] else response([item(i) for i in range(100)]))
        self.assertEqual(prev,seed(3))
        with self.assertRaises(ValueError):
            inv.merge_snapshot(prev, dict(start='2024-01-04 11:01:00', end='2024-01-04 12:05:00', rows=[]))

    def test_expiry_and_cli_isolation(self):
        from argparse import Namespace
        with tempfile.TemporaryDirectory() as tmp, patch.object(inv.subprocess,'run') as cli, patch.dict(
            inv.os.environ, CREDENTIALS_DIRECTORY=tmp, UNRELATED_CREDENTIAL='ignore'):
            args=Namespace(catalog=Path(tmp)/'snapshot',cli='/example/bin/cli',until=START)
            inv.run(args)
            cli.assert_not_called()
            publish(args.catalog,seed(3))
            (Path(tmp)/'app.json').write_text(json.dumps(dict(app_key='test',app_secret='synthetic')))
            args.until=(inv.now()+dt.timedelta(days=1)).strftime(inv.TIME_FORMAT)
            cli.return_value.stdout=json.dumps(response([item(0,5)])).encode()
            inv.run(args)
            cmd=cli.call_args.args[0]
            self.assertEqual(cmd[1:5], ['api','call','--method','erp.stockquantity.get'])
            self.assertIn('gmtModifiedStart',cmd[-1])
            self.assertNotIn('synthetic',str(cmd))
            env=cli.call_args.kwargs['env']
            self.assertEqual(env['JKY_APP_SECRET'],'synthetic')
            self.assertNotIn('UNRELATED_CREDENTIAL',env)
            self.assertEqual(load_report(args.catalog)['rows'][0]['useQuantity'],5)

    def test_distributed_burst_shrinks_interval_without_extending_call_budget(self):
        start = inv.ts(START)
        clock = start + dt.timedelta(hours=2, minutes=1)
        updates = 2150
        calls = []
        def fetch(params):
            calls.append(params)
            self.assertEqual(params['gmtModifiedStart'], START)
            self.assertEqual(params['pageSize'], 100)
            seconds = int((inv.ts(params['gmtModifiedEnd']) - start).total_seconds())
            count = updates * seconds // 7200
            offset = params['pageIndex'] * 100
            reply = response([item(i) for i in range(offset, min(count, offset+100))])
            reply['result']['data']['totalResults'] = count
            return reply
        with patch.object(inv,'now',return_value=clock):
            result = inv.refresh(seed(1), fetch)
        self.assertLessEqual(len(calls), 20)
        self.assertEqual(result['end'], '2024-01-04 12:00:00')
        self.assertEqual(len(result['rows']), 1075)
        self.assertEqual(result['rows'][-1]['quantityId'], '1075')

    def test_dense_two_thousand_rows_resume_only_after_real_tail(self):
        from argparse import Namespace
        import contextlib
        import io
        calls = []
        def cli(cmd, **opts):
            params = json.loads(cmd[-1])
            calls.append(params)
            offset = params['pageIndex'] * 100
            rows = [item(i, '16.00') for i in range(offset, min(offset+100, 2000))]
            return Namespace(stdout=json.dumps(response(rows)).encode())
        with tempfile.TemporaryDirectory() as tmp, patch.dict(inv.os.environ, CREDENTIALS_DIRECTORY=tmp), \
                patch.object(inv.subprocess, 'run', side_effect=cli):
            root = Path(tmp)
            path, progress = root/'catalog', root/'.catalog.pending'
            (root/'app.json').write_text(json.dumps(dict(app_key='test',app_secret='synthetic')))
            args = Namespace(catalog=path, cli='/fixture/cli', until=(inv.now()+dt.timedelta(days=1)).strftime(inv.TIME_FORMAT))
            publish(path, seed(2), group_read=True)
            before = path.read_bytes()
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                inv.run(args)
            self.assertIn('保留旧快照',err.getvalue())
            self.assertIn('下轮续查',err.getvalue())
            self.assertEqual([p['pageIndex'] for p in calls],list(range(20)))
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(progress.stat().st_mode & 0o777,0o600)
            self.assertNotIn('excluded',progress.read_text())
            cutoff = calls[-1]['gmtModifiedEnd']
            calls.clear()
            inv.run(args)
            self.assertLessEqual(len(calls),20)
            self.assertTrue(all(q['gmtModifiedEnd']==cutoff for q in calls))
            self.assertEqual([p['pageIndex'] for p in calls],[0,19,20])
            self.assertFalse(progress.exists())
            result = load_report(path)
            self.assertEqual(result['end'],cutoff)
            self.assertEqual(len(result['rows']),2000)
            self.assertEqual({r['useQuantity'] for r in result['rows']},{16})

    def test_resume_rejects_shifted_pages_or_damaged_prefix(self):
        prev = seed(2)
        def full(q):
            first = q['pageIndex'] * 100
            return response([item(i) for i in range(first,first+100)])
        with tempfile.TemporaryDirectory() as tmp, patch.object(inv,'MAX_PAGES',4):
            pending = Path(tmp)/'progress'
            with self.assertRaises(inv.Pending):
                inv.refresh(prev,full,progress=pending)
            def moved(q):
                page = full(q)
                if q['pageIndex'] == 3:
                    page['result']['data']['goodsStockQuantity'][0] = item(300, 51)
                return page
            with self.assertRaisesRegex(inv.PagingError, '发生变化'):
                inv.refresh(prev,moved,progress=pending)
            self.assertFalse(pending.exists())
            with self.assertRaises(inv.Pending):
                inv.refresh(prev,full,progress=pending)
            pending.write_text(pending.read_text().replace('"useQuantity":0','"useQuantity":9'))
            with self.assertRaisesRegex(inv.PagingError,'已失效'):
                inv.refresh(prev,lambda _:self.fail('bad checkpoint triggered a read'),progress=pending)
            self.assertFalse(pending.exists())
            self.assertEqual(prev,seed(2))

    def test_details_must_match_declared_total_and_include_all_pages(self):
        prev = seed(2)
        full = response([item(i) for i in range(100)])
        full['result']['data']['totalResults'] = '101'
        for reply in [dict(code=200),dict(code=200,result=[]),response([]),
                      dict(code=200,result={'data':dict(goodsStockQuantity=[item(100)],totalResults=102)}),
                      dict(code=200,result={'data':dict(goodsStockQuantity=[item(100)],hasNext=True)}),
                      dict(code=200,result=dict(hasNext='TRUE',data=dict(goodsStockQuantity=[item(100)]))),
                      dict(code=200,result=dict(totalResults=102,data=dict(goodsStockQuantity=[item(100)],totalResults=101)))]:
            with self.subTest(reply=reply), self.assertRaises(inv.PagingError):
                inv.refresh(prev,lambda q:reply if q['pageIndex'] else full)
        self.assertEqual(len(inv.refresh(prev,lambda q:response([item(100)]) if q['pageIndex'] else full)['rows']),101)

    def test_compact_publishing_of_long_names_and_file_limit(self):
        import jackyun_report
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'inventory.json'
            snap = seed(inv.MAX_ITEMS)
            for r in snap['rows']:
                r.update(goodsName='样'*120,skuName='蓝'*30)
            self.assertTrue(publish(path, snap, group_read=True))
            self.assertLess(path.stat().st_size,jackyun_report.MAX_FILE_BYTES)
            self.assertEqual(len(load_report(path)['rows']),15000)
            before = path.stat().st_ino
            for r in snap['rows']:
                r.update(goodsName='长'*250)
            with self.assertRaises(ValueError):
                publish(path, snap, group_read=True)
            self.assertEqual(path.stat().st_ino,before)


    def test_nineteen_full_pages_and_one_short_page_are_not_repeated(self):
        calls = []
        def sequential(q):
            self.assertEqual(q['pageIndex'],len(calls))
            calls.append(q)
            offset = q['pageIndex']*100
            return response([item(i) for i in range(offset,min(offset+100,1999))])
        result = inv.refresh(seed(2),sequential)
        self.assertEqual(len(calls),20)
        self.assertEqual(len(result['rows']),1999)
        self.assertEqual(result['rows'][-1]['quantityId'],'1999')

    def test_multiple_dense_windows_and_endless_response_stay_bounded(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(inv, 'MAX_PAGES', 5):
            prev, pending = seed(1), Path(tmp)/'progress'
            calls = []
            def fetch(q):
                offset = q['pageIndex']*100
                calls.append(q['pageIndex'])
                return response([item(i) for i in range(offset, min(offset+100,1291))])
            for expected in (list(range(5)),[0,4,5,6,7],[0,7,8,9,10]):
                calls.clear()
                with self.assertRaises(inv.Pending):
                    inv.refresh(prev,fetch,progress=pending)
                self.assertEqual(calls,expected)
                self.assertEqual(prev,seed(1))
            calls.clear()
            result = inv.refresh(prev,fetch,progress=pending)
            self.assertEqual(calls,[0,10,11,12])
            self.assertEqual(len(result['rows']),1291)
            self.assertEqual(len(set(r['skuId'] for r in result['rows'])),1291)
            pending.unlink()
            calls.clear()
            with patch.object(inv, 'MAX_ITEMS', 500):
                with self.assertRaises(inv.Pending):
                    inv.refresh(prev,fetch,progress=pending)
                self.assertEqual(len(calls), 5)
                calls.clear()
                with self.assertRaisesRegex(inv.PagingError, '超出目录上限'):
                    inv.refresh(prev,fetch,progress=pending)
                self.assertEqual(calls,[0,4,5])
                self.assertEqual(prev,seed(1))
