"""Synthetic inventory examples shared with the inventory summary's business rules."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stock_alert_rules import evaluate


def row(sku, warehouse, available, **kwargs):
    return dict(dict(skuId=sku, ownerId='01', warehouseId=warehouse, warehouseName='仓' + str(warehouse),
                     unitName='件', goodsName='示例商品', goodsNo='SKU', skuName='默认规格',
                     skuBarcode='001', useQuantity=available), **kwargs)


def report(*items):
    return {'kind': 'inventory', 'rows': list(items)}


class AlertRulesTests(unittest.TestCase):
    def test_warehouse_exceptions_and_quantity_alerts_overlap_only_once(self):
        data = report(row('a', 1, 30, currentQuantity=31, lockedQuantity=1, warehouseName='示例测试仓'),
                      row('a', 2, -3, currentQuantity=0, lockedQuantity=3),
                      row('a', 3, -5, currentQuantity=5, lockedQuantity=10),
                      row('b', 1, 9), row('b', 2, -1, currentQuantity=-1, lockedQuantity=0),
                      row('c', 1, 1), row('c', 2, -1, currentQuantity=2, lockedQuantity=1),
                      row('d', 1, -5), row('e', 1, None, currentQuantity=-3), row('f', 1, 1))
        result = evaluate(data)
        self.assertEqual(result['stats'], dict(total=6, positive=3, normal=1, low=2, out=1, negative=5,
                                               deficit=1, unknown=1, empty=0, alerts=6))
        self.assertEqual(result['unknown'], ['["01","e","件"]'])
        mixed = result['alerts']['["01","a","件"]']
        self.assertEqual([mixed[k] for k in ('available', 'current', 'locked', 'status')], [22, 36, 14, 'normal'])
        self.assertEqual(mixed['warehouses'], ['1', '2', '3'])
        self.assertEqual([i['reason'] for a in result['alerts'].values() for i in a['issues']],
                         ['现存为零，仍有锁定', '锁定超过现存', '现存为负', '请核对可用量', '现存或锁定未提供', '现存为负'])
        self.assertEqual(evaluate(data, 0)['stats']['alerts'], 5)
        self.assertEqual(evaluate(report(*reversed(data['rows']))), result)

    def test_candidate_requires_complete_current_verification_of_every_warehouse(self):
        rows = [row('a', 2, 8, currentQuantity='8.25', lockedQuantity='0.25', quantityId='12'),
                row('a', 1, 3, currentQuantity=5, lockedQuantity=2, quantityId='11')]
        data = report(*rows)
        key = '["01","a","件"]'
        check = dict(state='complete', verified_ids=['11', '12'])
        snap = evaluate(dict(data, hot_check=check))
        self.assertEqual(snap['recovered_candidates'], {key: dict(
            goods_no='SKU', name='示例商品', spec='默认规格', barcode='001', unit='件',
            available=11, current='13.25', locked='2.25', issues=[], status='normal', warehouses=['1', '2'])})
        self.assertEqual((snap['stats']['normal'], snap['stats']['alerts'], snap['alerts']), (1, 0, {}))
        self.assertEqual(snap['keys'], [key])
        for bad in (None, {}, dict(check, state='failed'), dict(check, state='partial'),
                    dict(check, verified_ids='11,12'), dict(check, verified_ids=['11'], last_verified_at={'12': 'old'})):
            with self.subTest(check=bad):
                result = evaluate(dict(data, hot_check=bad))
                self.assertEqual(result['recovered_candidates'], {})
                self.assertEqual(result['stats'], snap['stats'])

    def test_missing_or_inconsistent_warehouse_never_signals_recovery(self):
        base = row('a', 1, 30, currentQuantity=32, lockedQuantity=2, quantityId='11')
        other = row('a', 2, 1, currentQuantity=3, lockedQuantity=2, quantityId='12')
        check = dict(state='complete', verified_ids=['11', '12'])
        for change in (dict(quantityId=''), dict(quantityId='11'), dict(skuBarcode=' '),
                       dict(warehouseId=1), dict(warehouseId=''), dict(useQuantity=None),
                       dict(currentQuantity=''), dict(lockedQuantity=None), dict(lockedQuantity=1),
                       dict(lockedQuantity=-1, currentQuantity=0), dict(currentQuantity=-1),
                       dict(useQuantity=-2, currentQuantity=0)):
            with self.subTest(change=change):
                snap = evaluate(dict(report(base, dict(other, **change)), hot_check=check))
                self.assertEqual(snap['recovered_candidates'], {})
        for quantity, threshold in ((0, 10), (10, 10), (10, 9), (11, 11)):
            one = dict(base, useQuantity=quantity, currentQuantity=quantity, lockedQuantity=0)
            snap = evaluate(dict(report(one), hot_check=dict(check, verified_ids=['11'])), threshold)
            self.assertEqual(snap['recovered_candidates'], {})

    def test_zero_without_activity_never_alerts_and_missing_is_not_zero(self):
        snap = report(row('a', 1, 0), row('b', 1, 0, currentQuantity=0, lockedQuantity=0),
                      row('c', 1, 0, currentQuantity=1, lockedQuantity=1),
                      row('d', 1, 0, lockedQuantity=2),
                      row('e', 1, 3, currentQuantity=7, lockedQuantity=4), row('e', 2, 2))
        res = evaluate(snap)
        self.assertEqual((res['stats']['out'], res['stats']['empty'], res['stats']['alerts']), (2, 2, 3))
        partial = res['alerts']['["01","e","件"]']
        self.assertEqual(partial['available'], 5)
        self.assertIsNone(partial['current'])
        self.assertIsNone(partial['locked'])

    def test_distinct_codes_owners_units_threshold_and_invalid_input(self):
        data = report(row('a', 1, 8), row('a', 2, 2), row('a', 3, 11, unitName='箱'),
                      row('a', 1, 11, ownerId='02'), row('b', 1, 11))
        self.assertEqual(evaluate(data)['stats']['total'], 4)
        self.assertEqual(evaluate(data, '11')['stats']['alerts'], 4)
        self.assertEqual(evaluate(data, 9)['alerts'], {})
        for wrong in (None, -1, False, 1.5, 1000000000, ''):
            self.assertEqual(evaluate(data, wrong)['stats']['low'], 1)
        for bad in (None, {}, dict(rows=data['rows']), report(), report(None)):
            with self.assertRaises(ValueError):
                evaluate(bad)

    def test_duplicate_missing_identity_or_invalid_lock_never_merges(self):
        data = report(row('a', 1, 1), row('a', 1, 2), row('', 1, 2), row('', 2, 3),
                      row('b', 1, 1, unitName=''), row('c', 1, 1, lockedQuantity=-1),
                      row('d', 2, 10), row('d', 3, None))
        res = evaluate(data)
        self.assertEqual(res['stats']['unknown'], 6)
        self.assertEqual(res['unknown'], res['keys'])
        self.assertEqual(res['alerts'], {})

    def test_decimals_and_large_totals_are_json_safe(self):
        data = report(row('a', 1, 2**53-1, currentQuantity='0.1111111111111111', lockedQuantity='0.1'),
                      row('a', 2, 3, currentQuantity='0.2', lockedQuantity='0.2'),
                      row('a', 3, -1, currentQuantity=0, lockedQuantity=1))
        result = json.loads(json.dumps(evaluate(data)))['alerts']['["01","a","件"]']
        self.assertEqual(result['available'], '9007199254740993')
        self.assertEqual(result['current'], '0.3111111111111111')
        self.assertEqual(result['locked'], '1.3')

    def test_authoritative_piece_labels_require_all_warehouses(self):
        raw = dict(goodsName='精华120ml（正装）', unitName='ml', displayUnit='个', displaySpec='假标签')
        data = report(row('01', 1, 5, **raw), row('01', 2, -1, **raw))
        key = '["01","01","ml"]'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'units.json'
            with patch.dict(os.environ, ERP_JKY_DISPLAY_UNITS_FILE=str(path)):
                self.assertEqual(evaluate(data)['alerts'][key]['unit'], 'ml')
                path.write_text(json.dumps([dict(ownerId='01', skuId='01', goodsNo='SKU',
                                                 skuBarcode='001', capacityMl='120')]))
                item = evaluate(data)['alerts'][key]
                self.assertEqual([item[k] for k in ('name', 'spec', 'unit', 'available')],
                                 ['精华（正装）', '120 ml', '个', 4])
                self.assertEqual(data['rows'][0]['displaySpec'], '假标签')
                data['rows'][1]['skuBarcode'] = '002'
                self.assertEqual(evaluate(data)['alerts'][key]['unit'], 'ml')
