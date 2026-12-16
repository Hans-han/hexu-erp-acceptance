"""Presentation rules must never convert quantities or change the original binding."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import inventory_display
from test_inventory_catalog import item


def source(n=1, **other):
    return dict(item(n, 34, goodsName='演示精华 10ml', skuName='默认规格',
                     goodsNo='000' + str(n), currentQuantity='37', lockedQuantity=3,
                     unitName='ml'), **other)


def rule(row, size='10'):
    return {k: str(row[k]) for k in ('ownerId', 'skuId', 'goodsNo', 'skuBarcode')} | {'capacityMl': size}


class DisplayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'rules.json'
        env = patch.dict(os.environ, ERP_JKY_DISPLAY_UNITS_FILE=str(self.path))
        env.start()
        self.addCleanup(env.stop)
        self.row = source()
        self.configure(rule(self.row))

    def configure(self, *rules):
        self.path.write_text(json.dumps(rules))

    def display(self, *rows):
        snap = dict(kind='inventory', rows=list(rows))
        original = deepcopy(snap)
        result = inventory_display.with_display_units(snap)
        self.assertEqual(snap, original)
        self.assertEqual([{k: r[k] for k in before} for r, before in zip(result['rows'], rows)], list(rows))
        return result['rows']

    def test_only_verified_skus_across_warehouses(self):
        second = source(2, goodsName='演示精华120ml（赠品）')
        self.configure(rule(self.row), rule(second, '120'))
        rows = self.display(self.row, source(warehouseId='99', useQuantity=-2, currentQuantity='0.00'),
                            second, source(3), source(ownerId='9'))
        self.assertEqual([r.get('displayUnit') for r in rows], ['个', '个', '个', None, None])
        self.assertEqual([r.get('displaySpec') for r in rows[:3]], ['10 ml', '10 ml', '120 ml'])

    def test_conflicting_warehouse_invalidates_entire_sku(self):
        for mismatch in (dict(goodsNo='1'), dict(skuBarcode='new'), dict(unitName='瓶'),
                         dict(skuName='散装'), dict(currentQuantity='1.5'), dict(lockedQuantity='0.25'),
                         dict(goodsName='产品 110ml'), dict(goodsName='产品10ml + 120ml'),
                         dict(goodsName='产品 0.10ml'), dict(goodsName='精华10ml*2'),
                         dict(goodsName='精华2 × 10ml')):
            with self.subTest(mismatch=mismatch):
                rows = self.display(self.row, source(warehouseId='100', **mismatch))
                self.assertFalse(any('displayUnit' in r for r in rows))

    def test_no_unverified_fallback(self):
        self.configure(rule(self.row), rule(self.row))
        self.assertEqual(self.display(self.row), [self.row])
        for content in ('invalid', '{}', '[]', '[null]', '[{"skuId":3}]', '['*1100):
            self.path.write_text(content)
            self.assertEqual(self.display(self.row), [self.row])
        self.path.unlink()
        self.assertEqual(self.display(self.row), [self.row])
