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
