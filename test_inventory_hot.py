"""Coverage for lock changes not reflected in the modification-time feed."""
import contextlib
import io
import json
import tempfile
import unittest
from argparse import Namespace
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import inventory_catalog as inv
from test_inventory_catalog import START, item, response


def catalog(*rows):
    return inv.merge_snapshot(None, dict(start=START, end=START, observed_at=START, rows=list(rows)))


class HotInventoryTests(unittest.TestCase):
    def test_same_barcode_different_warehouses_and_unseen_lock_changes(self):
        before = catalog(item(0, 3, currentQuantity=7, lockedQuantity=4, reserveQuantity=0),
                         item(1, 0, skuBarcode='00000000'), item(2, 1, skuBarcode=''),
                         item(3, 0), item(4, -1, skuBarcode='1,2'))
        original = json.dumps(before)
        requests = []
        def fetch(q):
            requests.append(q)
            return response([item(0, 2, currentQuantity='7.00', lockedQuantity=5),
                             item(1,-1,skuBarcode='00000000',lockedQuantity=1)])
        out = inv.hot_refresh(before, fetch)
        self.assertEqual(json.dumps(before), original)
        self.assertEqual([r['useQuantity'] for r in out['rows']], [2,-1,1,0,-1])
        self.assertEqual(out['rows'][1]['lockedQuantity'],1)
        self.assertNotIn('reserveQuantity',out['rows'][0])
        self.assertEqual([r['skuBarcode'] for r in requests], ['00000000'])
        for key in ('start', 'end', 'observed_at', 'changed'):
            self.assertEqual(out[key],before[key])

    def test_identity_and_current_quantity_are_mandatory(self):
        before=catalog(item(0,-1))
        incoming=item(0,0,lockedQuantity=0)
        for updates in [dict(quantityId=2),dict(ownerId=3),dict(warehouseId=2),dict(goodsNo='x'),
                        dict(unitName='组'),dict(skuBarcode='4'),dict(skuId='42'),dict(warehouseCode='x'),
                        dict(currentQuantity=None),dict(currentQuantity=3),dict(lockedQuantity=None)]:
            with self.subTest(updates=updates):
                self.assertEqual(inv.apply_hot_rows(before,[dict(incoming, **updates)]),before)
        with self.assertRaises(ValueError):
            inv.apply_hot_rows(before,[incoming,incoming])
        self.assertEqual(inv.apply_hot_rows(before,[]) ,before)
        updated=inv.apply_hot_rows(before,[incoming])
        self.assertEqual(updated['rows'][0]['lockedQuantity'],0)
        self.assertEqual(updated['rows'][0]['useQuantity'],0)

    def test_no_unbounded_requests_and_positive_priority(self):
        before=catalog(*(item(i,-1 if i < 90 else 1) for i in range(92)))
        calls=[]
        def fetch(params):
            self.assertEqual(params['pageIndex'],0)
            self.assertEqual(params['pageSize'],100)
            self.assertLessEqual(len(params['skuBarcode'].split(',')),15)
            calls.append(params['skuBarcode'])
            return response([])
        self.assertEqual(inv.hot_refresh(before,fetch),before)
        self.assertEqual(len(calls),5)
        codes=','.join(calls).split(',')
        self.assertEqual(len(set(codes)),75)
        self.assertEqual(set(codes[:2]),{item(i)['skuBarcode'] for i in (90,91)})
        self.assertEqual(inv.hot_refresh(catalog(item(1),item(2,1,skuBarcode=' ')),lambda q:self.fail()),catalog(item(1),item(2,1,skuBarcode=' ')))

    def test_bad_page_preserves_entire_input(self):
        before=catalog(item(1,2))
        item1=item(1,1,lockedQuantity=3)
        for page in [dict(code=400), response([item1]*100), response([item1,item1]),
                     dict(code=200,result=dict(hasNext=True,data=dict(goodsStockQuantity=[item1]))),
                     dict(code=200,result=dict(data=dict(goodsStockQuantity=[item1],totalResults=2)))]:
            with self.subTest(),self.assertRaises(ValueError):
                inv.hot_refresh(before,lambda q:page)
            self.assertEqual(before['rows'][0]['useQuantity'],2)

    def test_failed_extra_lookup_keeps_already_published_increment(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(inv.os.environ,CREDENTIALS_DIRECTORY=tmp):
            root=Path(tmp)
            (root/'app.json').write_text(json.dumps(dict(app_key='test',app_secret='synthetic')))
            path=root/'catalog.json'
            inv.publish(path,catalog(item(0,1)))
            options=Namespace(catalog=path,cli='/fixture/cli',until=(inv.now()+timedelta(days=1)).strftime(inv.TIME_FORMAT))
            def run(cmd,**kwargs):
                if 'skuBarcode' in json.loads(cmd[-1]):
                    raise OSError('forbidden-log-text')
                return Namespace(stdout=json.dumps(response([item(0,3)])).encode())
            log=io.StringIO()
            with patch.object(inv.subprocess,'run',side_effect=run),contextlib.redirect_stderr(log):
                inv.run(options,verify_active=True)
            self.assertIn('定向',log.getvalue())
            self.assertNotIn('forbidden-log-text',log.getvalue())
            result=inv.load_report(path)
            self.assertEqual(result['rows'][0]['useQuantity'],3)
            self.assertGreater(result['end'],START)
