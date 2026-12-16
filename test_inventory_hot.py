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
        after = inv.hot_refresh(before,fetch)
        self.assertEqual(after['rows'],before['rows'])
        self.assertEqual(after['hot_check']['state'], 'partial')
        self.assertEqual(after['hot_check']['checked_rows'], 0)
        self.assertEqual(len(calls),5)
        codes=','.join(calls).split(',')
        self.assertEqual(len(set(codes)),75)
        self.assertEqual(set(codes[:2]),{item(i)['skuBarcode'] for i in (90,91)})
        inactive = catalog(item(1),item(2,1,skuBarcode=' '))
        empty = inv.hot_refresh(inactive,lambda q:self.fail())
        self.assertEqual(empty['rows'],inactive['rows'])
        self.assertEqual(empty['hot_check']['total_barcodes'], 0)
        self.assertEqual(empty['hot_check']['verified_ids'], [])

    def test_rotates_76_active_codes_fairly_after_save_and_reload(self):
        before = catalog(*(item(i, 5, currentQuantity=5) for i in range(76)))
        rows = {r['skuBarcode']: dict(r, lockedQuantity=3, useQuantity=2) for r in before['rows']}
        calls = []
        def fetch(params):
            batch = params['skuBarcode'].split(',')
            calls.append(batch)
            return response([rows[code] for code in batch])
        first = inv.hot_refresh(before, fetch)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'catalog.json'
            inv.publish(path, first)
            second = inv.hot_refresh(inv.load_report(path), fetch)
        self.assertNotIn('hot_check', before)
        self.assertEqual([len(b) for b in calls], [15] * 10)
        self.assertEqual(first['rows'][-1]['useQuantity'], 5)
        self.assertEqual(second['rows'][-1]['useQuantity'], 2)
        for out in (first, second):
            self.assertEqual(out['end'], before['end'])
            self.assertEqual(out['hot_check']['state'], 'partial')
            self.assertEqual(out['hot_check']['total_barcodes'], 76)
            self.assertEqual(out['hot_check']['checked_barcodes'], 75)
        ids = set(first['hot_check']['verified_ids']) | set(second['hot_check']['verified_ids'])
        self.assertEqual(len(ids), 76)

    def test_spare_batch_walks_past_unreturned_codes_across_refresh_and_reload(self):
        before = catalog(*(item(i, 3, currentQuantity=3) if i < 51 else item(i) for i in range(82)))
        codes = [r['skuBarcode'] for r in before['rows']]
        source = {r['skuBarcode']: dict(r, lockedQuantity=0) for r in before['rows']}
        calls = []
        def fetch(params):
            batch = params['skuBarcode'].split(',')
            calls.append(batch)
            return response([source[b] for b in batch if b not in codes[51:66]])
        first = inv.hot_refresh(before, fetch, fill_missing=True)
        self.assertEqual([len(b) for b in calls], [15, 15, 15, 6, 15])
        self.assertEqual(calls[-1], codes[51:66])
        self.assertEqual({code for batch in calls[:4] for code in batch}, set(codes[:51]))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'report.json'
            inv.publish(path, first)
            prev = inv.load_report(path)
        end = (inv.ts(START) + timedelta(seconds=1)).strftime(inv.TIME_FORMAT)
        fresh = inv.merge_snapshot(prev, dict(start=START, end=end, observed_at=end, rows=[]))
        second = inv.hot_refresh(fresh, fetch, previous=prev, fill_missing=True)
        self.assertEqual(len(calls), 10)
        self.assertEqual(calls[-1], codes[66:81])
        self.assertEqual(second['hot_check']['checked_rows'], 51)
        self.assertEqual(second['hot_check']['state'], 'complete')
        self.assertEqual(second['rows'][66]['lockedQuantity'], 0)
        self.assertNotIn('lockedQuantity', second['rows'][51])
        for offset in (-1, len(codes), True, '7'):
            with self.assertRaises(ValueError):
                inv.validate_catalog(dict(second, hot_check=dict(second['hot_check'], fill_cursor=offset)))

    def test_no_backfill_when_all_batches_needed_for_active_barcodes(self):
        before = catalog(*(item(i, 1 if i < 61 else 0) for i in range(80)))
        calls = []
        def fetch(params):
            calls.extend(params['skuBarcode'].split(','))
            return response([])
        inv.hot_refresh(before, fetch, fill_missing=True)
        self.assertEqual(calls, [r['skuBarcode'] for r in before['rows'][:61]])

    def test_scheduled_https_increment_enriches_zero_rows_once_without_granting_reservations(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(inv.os.environ, CREDENTIALS_DIRECTORY=root):
            path = Path(root) / 'report.json'
            inv.publish(path, catalog(item(0)))
            (Path(root) / 'app.json').write_text(json.dumps(dict(app_key='test', app_secret='synthetic')))
            options = Namespace(catalog=path, cli=None, until=(inv.now()+timedelta(days=1)).strftime(inv.TIME_FORMAT))
            with patch.object(inv.jackyun_api, 'call', side_effect=[
                response([]), response([item(0, lockedQuantity=0)]), response([])
            ]) as api, contextlib.redirect_stdout(io.StringIO()):
                inv.run(options, verify_active=True)
                out = inv.load_report(path)
                self.assertEqual(out['rows'][0]['lockedQuantity'], 0)
                self.assertEqual(out['hot_check']['verified_ids'], [])
                inv.run(options, verify_active=True)
            self.assertEqual(api.call_count, 3)
            self.assertEqual(api.call_args_list[1].args[1]['skuBarcode'], item(0)['skuBarcode'])

    def test_backfill_only_enriches_missing_exact_matches_and_never_authorizes_stock(self):
        code = item(0)['skuBarcode']
        before = catalog(item(0), item(1, skuBarcode=code), item(2, skuBarcode=code, lockedQuantity=0),
                         item(3, skuBarcode=code), item(4, skuBarcode=''), item(5, skuBarcode='a,b'),
                         item(6, currentQuantity=None), item(7, lockedQuantity=0))
        def fetch(params):
            self.assertEqual(params['skuBarcode'], code)
            return response([item(0, -3, lockedQuantity=3), item(1, skuBarcode=code, lockedQuantity=0),
                             item(2, -2, skuBarcode=code, lockedQuantity=2),
                             item(3, skuBarcode=code, ownerId='7', lockedQuantity=0)])
        out = inv.hot_refresh(before, fetch, fill_missing=True)
        self.assertEqual(out['rows'][0]['useQuantity'], -3)
        self.assertEqual(out['rows'][0]['lockedQuantity'], 3)
        self.assertEqual(out['rows'][1]['lockedQuantity'], 0)
        self.assertEqual(out['rows'][2:], before['rows'][2:])
        self.assertEqual(out['hot_check']['verified_ids'], [])
        self.assertEqual(out['hot_check']['last_verified_at'], {})
        self.assertEqual(out['end'], before['end'])

    def test_bad_backfill_preserves_active_results_and_completed_batches(self):
        before = catalog(item(0, 2, currentQuantity=3), *(item(i) for i in range(1, 33)))
        live = item(0, 1, currentQuantity=3, lockedQuantity=2)
        for bad in [response([item(16, lockedQuantity=0)] * 2), response([item(16)] * 100),
                    response([item(31)]), dict(code=400, msg='untrusted')]:
            replies = iter([response([live]), response([item(1, lockedQuantity=0)]), bad])
            log = io.StringIO()
            with contextlib.redirect_stderr(log):
                out = inv.hot_refresh(before, lambda _: next(replies), fill_missing=True)
            self.assertNotIn('untrusted', log.getvalue())
            self.assertEqual(out['hot_check']['verified_ids'], ['1'])
            self.assertEqual(out['hot_check']['fill_cursor'], 31)
            self.assertEqual(out['rows'][0]['useQuantity'], 1)
            self.assertEqual(out['rows'][1]['lockedQuantity'], 0)
            self.assertEqual(out['rows'][2:], before['rows'][2:])

    def test_partial_same_code_does_not_validate_unmatched_warehouse_or_previous_round(self):
        before = catalog(item(0, 7), item(1, 5, skuBarcode='00000000'))
        matches = [dict(row, lockedQuantity=1) for row in before['rows']]
        complete = inv.hot_refresh(before, lambda q: response(matches))
        self.assertEqual(complete['hot_check']['state'], 'complete')
        partial = inv.hot_refresh(complete, lambda q: response([matches[0], dict(matches[1], skuId=12)]))
        check = partial['hot_check']
        self.assertEqual(check['state'], 'partial')
        self.assertEqual(check['verified_ids'], ['1'])
        self.assertEqual(check['checked_barcodes'], 0)
        self.assertEqual(check['checked_rows'], 1)
        for bad in (dict(verified_ids=['99']), dict(checked_rows=True), dict(state='failed'),
                    dict(state='complete'), dict(cursor=-1), dict(attempted_at='2000-01-01 00:00:00')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                inv.validate_catalog(dict(partial, hot_check=dict(check, **bad)))

    def test_recent_increment_beats_positive_priority_and_old_verification_is_invalidated(self):
        before = catalog(*(item(i, 5, currentQuantity=5) for i in range(20)))
        source = {r['skuBarcode']: dict(r, lockedQuantity=0) for r in before['rows']}
        first_time = inv.ts(START) + timedelta(minutes=1)
        second_time = first_time + timedelta(minutes=2)
        with patch.object(inv, 'now', return_value=first_time):
            first = inv.hot_refresh(before, lambda q: response([source[b] for b in q['skuBarcode'].split(',')]))
        next_stamp = second_time.strftime(inv.TIME_FORMAT)
        update = inv.merge_snapshot(first, dict(start=START, end=next_stamp, observed_at=next_stamp,
                                                rows=[item(19, -1, currentQuantity=5)]))
        calls = []
        def failing(params):
            calls.append(params['skuBarcode'].split(','))
            raise OSError('sensitive-information')
        with patch.object(inv, 'now', return_value=second_time):
            result = inv.hot_refresh(update, failing, previous=first, retain_on_error=True)
        check = inv.validate_catalog(result)['hot_check']
        self.assertEqual(calls[0][0], item(19)['skuBarcode'])
        self.assertEqual(check['state'], 'failed')
        self.assertEqual(check['attempted_at'], next_stamp)
        self.assertEqual(check['last_success_at'], first_time.strftime(inv.TIME_FORMAT))
        self.assertEqual(check['last_verified_at']['1'], first_time.strftime(inv.TIME_FORMAT))
        self.assertNotIn('20', check['last_verified_at'])
        self.assertEqual(check['verified_ids'], [])
        self.assertNotIn('sensitive-information', str(check))
        self.assertEqual(result['rows'][-1]['useQuantity'], -1)

    def test_bad_page_preserves_entire_input(self):
        before=catalog(item(1,2))
        item1=item(1,1,lockedQuantity=3)
        for page in [dict(code=400), response([item1]*100), response([item1,item1]),
                     dict(code=200,result=dict(hasNext=True,data=dict(goodsStockQuantity=[item1]))),
                     dict(code=200,result=dict(data=dict(goodsStockQuantity=[item1],totalResults=2)))]:
            with self.subTest(),self.assertRaises(ValueError):
                inv.hot_refresh(before,lambda q:page)
            self.assertEqual(before['rows'][0]['useQuantity'],2)

    def test_truncated_later_batch_invalidates_all_verification(self):
        before = catalog(*(item(i, 7) for i in range(16)))
        replies = iter([response([item(0, 1, lockedQuantity=6)]), response([item(15)] * 100)])
        out = inv.hot_refresh(before, lambda q: next(replies), retain_on_error=True)
        self.assertEqual(out['rows'], before['rows'])
        self.assertEqual(out['hot_check']['state'], 'failed')
        self.assertIn('满页',out['hot_check']['reason'])
        self.assertEqual(out['hot_check']['verified_ids'], [])

    def test_failed_extra_lookup_atomically_publishes_increment_with_failure(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(inv.os.environ,CREDENTIALS_DIRECTORY=tmp):
            root=Path(tmp)
            (root/'app.json').write_text(json.dumps(dict(app_key='test',app_secret='synthetic')))
            path=root/'catalog.json'
            inv.publish(path,catalog(item(0,1)))
            options=Namespace(catalog=path,cli='/fixture/cli',until=(inv.now()+timedelta(days=1)).strftime(inv.TIME_FORMAT))
            def run(cmd,**kwargs):
                if 'skuBarcode' in json.loads(cmd[-1]):
                    self.assertEqual(inv.load_report(path)['end'], START)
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
            self.assertEqual(result['hot_check']['state'], 'failed')
            self.assertEqual(result['hot_check']['verified_ids'], [])
            self.assertGreaterEqual(result['hot_check']['attempted_at'], result['observed_at'])
