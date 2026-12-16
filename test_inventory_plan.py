"""Exercise the real SQLite schema, audit and fulfilment with isolated synthetic fixtures."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
from argparse import Namespace
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import fulfillment
import inventory_catalog as catalog
import inventory_plan as plan
import jackyun_report
import promotions
import server
from test_inventory_catalog import item, response
import trade


class InventoryPlanTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / 'catalog.json'
        env = patch.dict(os.environ, ERP_DB=str(self.path.with_name('erp.sqlite3')), ERP_DEMO='0',
                         ERP_ADMIN_USER='owner', ERP_ADMIN_PASSWORD='isolated-example',
                         ERP_JKY_INVENTORY_FILE=str(self.path))
        env.start()
        self.addCleanup(env.stop)
        with patch.object(server, 'HASH_ROUNDS', 100):
            server.initialize()
        self.db = server.connect()
        self.addCleanup(self.db.close)
        self.now = catalog.now()
        self.first = self.day(1)
        self.publish()
        with self.db:
            self.db.executemany("INSERT INTO erp_users(name,role,password_hash) VALUES(?,?,'disabled')",
                                [('preview','viewer'), ('sales','editor'), ('accounts','editor')])
            self.ids = dict(self.db.execute('SELECT name,id FROM erp_users'))
            self.db.executemany("INSERT INTO erp_job_roles VALUES(?,?)",
                                [(self.ids['sales'], 'operations'), (self.ids['accounts'], 'finance')])
        self.uid = self.ids['sales']

    def publish(self, count=10, *, age=0, **updates):
        stamp = (self.now - dt.timedelta(hours=age)).strftime(catalog.TIME_FORMAT)
        updates.setdefault('currentQuantity', max(1, count))
        self.snapshot = catalog.merge_snapshot(None, dict(start=stamp, end=stamp,
            observed_at=self.now.strftime(catalog.TIME_FORMAT), rows=[
                item(1, count, **updates), item(2, 20, currentQuantity=20)]))
        self.verify_and_publish()

    def verify_and_publish(self):
        rows = [dict(r, lockedQuantity=r['currentQuantity'] - r['useQuantity']) for r in self.snapshot['rows']]
        with patch.object(catalog, 'now', return_value=self.now):
            self.snapshot = catalog.hot_refresh(self.snapshot, lambda q: response(rows))
        jackyun_report.publish(self.path, self.snapshot)

    def day(self, offset):
        return (self.now.date() + dt.timedelta(days=offset)).isoformat()

    def group(self, code, *, start=1, end=4, alias=False, bound=True, lines=1):
        items = []
        for row in self.snapshot['rows'][:lines]:
            values = dict(sku=row['skuId'] if alias else row['skuBarcode'], name='仅测试',
                          warehouse=row['warehouseId'] if alias else row['warehouseName'],
                          supply_cents=10, cost_cents=1)
            if bound:
                values['jackyun_binding'] = {k:row[k] for k in
                    ('ownerId','warehouseId','skuId','quantityId','unitName')}
            items.append(values)
        with self.db:
            trade.create_group(self.db, dict(code=code, name='排期', client='测试', brand='货主'+code,
                               starts_on=self.day(start), ends_on=self.day(end),items=items))
        return items[0]['sku']

    def draft(self, group, count, actor=None):
        sku = self.db.execute('SELECT sku FROM tr_items WHERE group_code=? ORDER BY sku', (group,)).fetchone()[0]
        return plan.preview(self.db, group, [dict(sku=sku, capacity=count)], actor_id=actor or self.uid)

    def lock(self, review, db=None, actor=None):
        items = [dict(sku=line['sku'], capacity=line['capacity']) for line in review['items']]
        return plan.confirm(db or self.db, review['group_code'], items,
                            actor_id=actor or self.uid, revision=review['revision'])

    def test_warning_is_read_only_replay_and_order_quota(self):
        sku = self.group('A')
        self.group('B', alias=True)
        before = self.path.read_bytes()
        draft = self.draft('A', 7)
        self.assertEqual(draft['items'][0]['peers'][0]['group_code'], 'B')
        self.assertFalse(draft['items'][0]['peers'][0]['confirmed'])
        self.assertEqual(fulfillment.limits(self.db), [])
        self.assertEqual(self.lock(draft)['count'], 1)
        self.assertTrue(self.lock(draft)['duplicate'])
        self.assertEqual(len(fulfillment.limits(self.db)), 1)
        self.assertIsNone(self.db.execute('SELECT on_hand FROM tr_stock LIMIT 1').fetchone()[0])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM tr_stock_moves').fetchone()[0], 0)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.db.execute("""SELECT t.name FROM erp_trace t JOIN erp_trace r USING(request_id)
            WHERE t.action='INSERT tr_limits' AND r.action='inventory_plan.confirm'""").fetchone()[0], 'sales')
        with self.assertRaisesRegex(ValueError, '已有不同配额'):
            self.draft('A', 8)
        order = dict(source_id='A1', order_no='1', group_code='A', sku=sku, qty=4,
                     ordered_on=self.first, status='待发货')
        with self.db:
            trade.enter_order(self.db, order)
        self.proof('B', 4, False)
        peer = self.draft('B', 4)['items'][0]
        self.assertEqual((peer['pending'], peer['reserved_other'], peer['available'], peer['shortage']), (4,3,3,1))
        with self.assertRaisesRegex(ValueError, '配额不足'), self.db:
            trade.enter_order(self.db, dict(order, source_id='A2', order_no='2'))
        with self.db:
            trade.enter_order(self.db, dict(order, status='已取消', status_on=self.first))
        self.assertEqual(self.draft('B', 3)['items'][0]['available'], 3)

    def test_active_quotas_hold_across_dates_and_draft_warnings_include_boundary(self):
        self.group('A', end=2)
        self.group('B', start=3, alias=True)
        self.group('C', start=2, end=3)
        self.assertEqual([row['group_code'] for row in self.draft('A', 6)['items'][0]['peers']], ['C'])
        self.lock(self.draft('A', 6))
        draft = self.draft('B', 7)
        self.assertEqual(draft['items'][0]['reserved_other'], 6)
        self.assertFalse(draft['can_confirm'])
        with self.assertRaisesRegex(ValueError, '不足'):
            self.lock(draft)
        self.lock(self.draft('B', 3))
        self.lock(self.draft('C', 1))
        self.assertEqual(len(fulfillment.limits(self.db)), 3)

    def test_ended_plans_release_unused_capacity_but_pending_orders_still_count(self):
        sku = self.group('old', start=-2, end=-1)
        self.group('B', alias=True)
        with self.db:
            fulfillment.set_limit(self.db, dict(group_code='old', sku=sku, capacity=10))
            trade.enter_order(self.db, dict(source_id='A1', order_no='1', group_code='old',
                              sku=sku, qty=3, ordered_on=self.day(-2), status='待发货'))
        self.proof('B', 7, False)
        self.assertEqual(self.draft('B', 7)['items'][0]['available'], 7)
        with self.assertRaisesRegex(ValueError, '已结束'):
            self.draft('old', 10)

    def test_existing_quota_is_reused_and_fresh_review_required_after_same_day_change(self):
        sku = self.group('A')
        self.group('B', alias=True)
        with self.db:
            fulfillment.set_limit(self.db, dict(group_code='A', sku=sku, capacity=8))
        self.assertTrue(self.lock(self.draft('A', 8))['duplicate'])
        self.assertEqual(self.draft('B', 1)['items'][0]['available'], 2)
        draft = self.draft('B', 1)
        self.publish(12)
        with self.assertRaisesRegex(ValueError, '重新核对'):
            self.lock(draft)
        self.assertEqual(self.lock(self.draft('B', 4))['count'], 1)
        self.assertEqual(len(fulfillment.limits(self.db)), 2)

    def test_concurrent_alias_plans_never_overbook(self):
        self.group('A')
        self.group('B', alias=True)
        drafts = [self.draft(code, 6) for code in ('A', 'B')]
        barrier = threading.Barrier(2, timeout=10)
        def confirm(review):
            with contextlib.closing(server.connect()) as db:
                barrier.wait()
                try:
                    return self.lock(review, db)['count']
                except ValueError as error:
                    self.assertIn('不足', str(error))
                    return 0
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(confirm, drafts)), [0, 1])
        self.assertEqual([line['capacity'] for line in fulfillment.limits(self.db)], [6])

    def test_stale_untrusted_and_changed_stock(self):
        self.group('A')
        draft = self.draft('A', 6)
        for change, reason in [
                (dict(age=5), '4 小时'), (dict(skuBarcode='new'), '不一致'),
                (dict(unitName='箱'), '单位'), (dict(count=9), '已变化'), (dict(count=1), '不足')]:
            self.publish(**change)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, reason):
                self.lock(draft)
        self.path.write_text('{}')
        with self.assertRaisesRegex(ValueError, '快照'):
            self.lock(draft)
        self.assertEqual(fulfillment.limits(self.db), [])

    def test_no_confirmation_window_between_increment_and_lock_lookup(self):
        self.publish(currentQuantity=10, age=1)
        self.group('A')
        review = self.draft('A', 8)
        self.assertTrue(review['can_confirm'])
        path = self.path
        (path.parent/'app.json').write_text(json.dumps(dict(app_key='test',app_secret='synthetic')))
        opts = Namespace(catalog=path,cli='/fixture/cli',
                         until=(self.now+dt.timedelta(days=1)).strftime(catalog.TIME_FORMAT))
        def source(cmd, **kwargs):
            if 'skuBarcode' not in json.loads(cmd[-1]):
                return Namespace(stdout=json.dumps(response([])).encode())
            self.assertEqual(jackyun_report.load_report(path)['end'], self.snapshot['end'])
            with self.assertRaisesRegex(ValueError, '正在同步'):
                self.lock(review)
            if self.snapshot['end'] < (self.now - dt.timedelta(hours=4)).strftime(catalog.TIME_FORMAT):
                with self.assertRaisesRegex(ValueError, '4 小时'):
                    self.draft('A', 8)
            live = item(1, 2, currentQuantity=10, lockedQuantity=8)
            return Namespace(stdout=json.dumps(response([live])).encode())
        for age in (1, 6):
            self.publish(currentQuantity=10, age=age)
            with patch.dict(os.environ, CREDENTIALS_DIRECTORY=str(path.parent)), \
                    patch.object(catalog.subprocess, 'run', side_effect=source):
                catalog.run(opts, verify_active=True)
            after = self.draft('A', 8)
            self.assertFalse(after['can_confirm'])
            self.assertEqual(after['items'][0]['available'], 2)
            self.assertEqual(after['items'][0]['shortage'], 6)
            self.assertEqual(fulfillment.limits(self.db), [])

    def test_failed_and_unmatched_stock_block_both_hold_and_confirmation(self):
        sku = self.group('A')
        previous = self.draft('A', 5)
        legacy = self.snapshot.copy()
        legacy.pop('hot_check')
        for report in (legacy, catalog.hot_refresh(self.snapshot, lambda q: dict(code=400), retain_on_error=True),
                       catalog.hot_refresh(self.snapshot, lambda q: response([self.snapshot['rows'][1]]))):
            jackyun_report.publish(self.path, report)
            review = self.draft('A', 5)
            self.assertFalse(review['can_confirm'])
            self.assertIsNone(review['items'][0]['available'])
            self.assertIn('复核', review['items'][0]['blocked_reason'])
            with self.assertRaisesRegex(ValueError, '复核'):
                self.lock(previous)
            with self.assertRaisesRegex(ValueError, '复核'):
                plan.hold(self.db, 'A', [dict(sku=sku, capacity=5)],
                          actor_id=self.uid, revision=review['revision'])
        self.assertEqual(fulfillment.limits(self.db), [])
        verified = catalog.hot_refresh(self.snapshot, lambda q: response([self.snapshot['rows'][0]]))
        jackyun_report.publish(self.path, verified)
        self.assertEqual(self.lock(self.draft('A', 5))['count'], 1)

    def test_new_period_window_or_revoked_role_blocks_write(self):
        self.group('A')
        for actor in (self.ids['accounts'], self.ids['preview']):
            draft = self.draft('A', 2, actor)
            self.assertFalse(draft['can_confirm'])
            with self.assertRaises(PermissionError):
                self.lock(draft, actor=actor)
        draft = self.draft('A', 2)
        with self.db:
            self.db.execute('INSERT INTO erp_disabled_users VALUES(?)', (self.uid,))
        with self.assertRaises(PermissionError):
            self.lock(draft)
        with self.db:
            self.db.execute('DELETE FROM erp_disabled_users WHERE user_id=?', (self.uid,))
            promotions.update_window(self.db, dict(group_code='A', starts_at=self.first+'T10:00',
                                                    ends_on=self.day(4)))
        with self.assertRaisesRegex(ValueError, '档期'):
            self.lock(draft)
        fresh = self.draft('A', 2)
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?', (self.first,))
        with self.assertRaisesRegex(sqlite3.IntegrityError, '关闭'):
            self.lock(fresh)
        self.assertEqual(fulfillment.limits(self.db), [])

    def test_second_sku_or_snapshot_race_rolls_back_quota_and_audit(self):
        self.group('A', lines=2)
        items = [dict(sku=r['skuBarcode'], capacity=4) for r in self.snapshot['rows']]
        draft = plan.preview(self.db, 'A', items, actor_id=self.uid)
        original = fulfillment.set_limit
        def apply(db, data):
            result = original(db, data)
            if data['sku'] == items[1]['sku']:
                self.publish(1)
            return result
        with patch.object(fulfillment, 'set_limit', apply), self.assertRaisesRegex(ValueError, '快照已切换'):
            self.lock(draft)
        self.assertEqual(fulfillment.limits(self.db), [])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM erp_trace WHERE action='INSERT tr_limits'").fetchone()[0], 0)
        self.assertFalse(self.db.execute('SELECT 1 FROM erp_trace_context').fetchone())

    def test_multiple_products_confirm_as_one_complete_group(self):
        self.group('A', lines=2)
        items = [dict(sku=r['skuBarcode'], capacity=4) for r in self.snapshot['rows']]
        with self.assertRaisesRegex(ValueError, '全部商品'):
            plan.preview(self.db, 'A', items[:1], actor_id=self.uid)
        with self.assertRaisesRegex(ValueError, '重复'):
            plan.preview(self.db, 'A', [items[0]]*2, actor_id=self.uid)
        failed = plan.preview(self.db, 'A', [items[0], dict(items[1], capacity=21)], actor_id=self.uid)
        with self.assertRaisesRegex(ValueError, '不足'):
            self.lock(failed)
        self.assertEqual(fulfillment.limits(self.db), [])
        approved = plan.preview(self.db, 'A', items, actor_id=self.ids['owner'])
        self.assertEqual(self.lock(approved, actor=self.ids['owner'])['count'], 2)

    def test_no_manual_stock_and_no_unbound_legacy_bypass(self):
        sku = self.group('A', bound=False)
        self.group('B', alias=True)
        with self.assertRaisesRegex(ValueError, '绑定'):
            self.draft('A', 2)
        with self.assertRaisesRegex(ValueError, '只接受'):
            plan.preview(self.db, 'A', [dict(sku=sku, capacity=2, useQuantity=999)], actor_id=self.uid)
        with self.db:
            fulfillment.set_limit(self.db, dict(group_code='A', sku=sku, capacity=9))
        with self.assertRaisesRegex(ValueError, '未绑定'):
            self.draft('B', 2)

    def proof(self, group, qty, included):
        draft = self.draft(group, qty)
        self.assertFalse(draft['can_confirm'])
        line = draft['items'][0]
        self.assertIsNone(line['available'])
        items = [dict(sku=line['sku'], capacity=qty)]
        args = dict(token=line['unresolved'][0]['token'], included=included, reference='DOC-1')
        with self.assertRaises(PermissionError):
            plan.reconcile(self.db, group, items, actor_id=self.uid, **args)
        plan.reconcile(self.db, group, items, actor_id=self.ids['owner'], **args)

    def test_shipment_never_releases_units_until_evidence_matches_new_status(self):
        self.publish(age=1)
        sku = self.group('A', start=0)
        self.group('B', start=0)
        self.lock(self.draft('A', 10))
        order = dict(source_id='A1', order_no='1', group_code='A', sku=sku, qty=10,
                     ordered_on=self.day(0), status_on=self.day(0), status='待发货')
        with self.db:
            trade.enter_order(self.db, order)
        self.proof('B', 1, False)
        self.assertEqual(self.draft('B', 1)['items'][0]['available'], 0)
        with self.db:
            trade.enter_order(self.db, dict(order, status='已发货'))
        draft = self.draft('B', 10)
        self.assertEqual(draft['items'][0]['shipped'], 10)
        with self.assertRaisesRegex(ValueError, '尚未核实'):
            self.lock(draft)
        self.proof('B', 10, False)
        self.assertEqual(self.draft('B', 10)['items'][0]['available'], 0)
        self.publish(0)
        self.proof('B', 1, True)
        self.assertEqual(self.draft('B', 1)['items'][0]['available'], 0)

    def test_pending_already_deducted_not_counted_twice(self):
        sku = self.group('A')
        self.group('B')
        self.lock(self.draft('A', 4))
        with self.db:
            trade.enter_order(self.db, dict(source_id='A1', order_no='1', group_code='A',
                              sku=sku, qty=4, ordered_on=self.first, status='待发货'))
        old = self.draft('B', 6)['items'][0]['unresolved'][0]['token']
        self.publish(6)
        with self.assertRaisesRegex(ValueError, '重新核对'):
            plan.reconcile(self.db, 'B', [dict(sku=sku, capacity=6)], actor_id=self.ids['owner'],
                           token=old, included=True, reference='STALE')
        self.proof('B', 6, True)
        draft = self.draft('B', 6)
        self.assertEqual(draft['items'][0]['available'], 6)
        self.assertEqual(self.lock(draft)['count'], 1)

    def test_holds_release_expiry_conversion_and_permissions(self):
        sku = self.group('A')
        self.group('B')
        items = [dict(sku=sku, capacity=8)]
        def reserve():
            return plan.hold(self.db, 'A', items, actor_id=self.uid, minutes=1,
                             revision=self.draft('A', 8)['revision'])['hold_id']
        token = reserve()
        self.assertEqual(self.draft('B', 3)['items'][0]['available'], 2)
        with self.assertRaisesRegex(ValueError, '先释放'):
            self.lock(self.draft('A', 9))
        with self.assertRaisesRegex(sqlite3.IntegrityError, '单仓入口'), self.db:
            trade.enter_order(self.db, dict(source_id='A1', order_no='1', group_code='A', sku=sku,
                              qty=1, ordered_on=self.first, status='待发货'))
        with self.assertRaises(PermissionError):
            plan.release(self.db, 'A', actor_id=self.ids['preview'], hold_id=token)
        with self.assertRaises(ValueError):
            plan.release(self.db, 'A', actor_id=self.uid, hold_id='wrong')
        self.assertEqual(plan.release(self.db, 'A', actor_id=self.uid, hold_id=token)['count'], 1)
        self.assertTrue(self.draft('B', 10)['can_confirm'])
        token = reserve()
        with patch.object(catalog, 'now', return_value=self.now+dt.timedelta(minutes=2)):
            self.assertTrue(self.draft('B', 10)['can_confirm'])
            with self.assertRaises(ValueError):
                plan.release(self.db, 'A', actor_id=self.uid, hold_id=token)
            reserve()
            self.lock(self.draft('A', 8))
            self.assertEqual(self.draft('B', 3)['items'][0]['available'], 2)

    def test_split_dispatch_uses_actual_warehouse_and_blocks_old_order(self):
        stamp = self.now.strftime(catalog.TIME_FORMAT)
        self.snapshot = catalog.merge_snapshot(None, dict(start=stamp, end=stamp, observed_at=stamp,
            rows=[item(1, 38, currentQuantity=38), item(1, 14, quantityId=3, warehouseId='3', currentQuantity=14,
                                    warehouseName='二仓', warehouseCode='003')]))
        self.verify_and_publish()
        sku = self.group('A', start=0)
        self.group('B', start=0)
        parts = [dict(quantity_id='2', capacity=28), dict(quantity_id='3', capacity=7)]
        items = [dict(sku=sku, capacity=35, parts=parts)]
        for wrong in ([parts[0]]*2, parts[:1], [dict(quantity_id='2', capacity=True)]):
            with self.assertRaises(ValueError):
                plan.preview(self.db, 'A', [dict(items[0], parts=wrong)], actor_id=self.uid)
        review = plan.preview(self.db, 'A', items, actor_id=self.uid)
        plan.confirm(self.db, 'A', items, actor_id=self.uid, revision=review['revision'])
        with self.assertRaisesRegex(sqlite3.IntegrityError, '单仓入口'), self.db:
            fulfillment.set_limit(self.db, dict(group_code='A', sku=sku, capacity=99))
        with self.assertRaisesRegex(ValueError, '配额不足'), self.db:
            trade.enter_order(self.db, dict(source_id='A1', order_no='1', group_code='A', sku=sku,
                              qty=1, ordered_on=self.day(0), status='待发货'))
        self.assertEqual(self.draft('B', 10)['items'][0]['available'], 10)
        def secondary():
            lines = [dict(sku=sku, capacity=8, parts=[dict(quantity_id='3', capacity=8)])]
            return plan.preview(self.db, 'B', lines, actor_id=self.uid)['items'][0]
        self.assertEqual(secondary()['shortage'], 1)
        def dispatch(qty, status):
            return plan.dispatch(self.db, 'A', sku, '3', source_id='D1', qty=qty, status=status, actor_id=self.uid)
        with self.assertRaisesRegex(ValueError, '不足'):
            dispatch(8, '待发货')
        self.assertEqual(dispatch(7, '待发货')['count'], 1)
        self.assertTrue(dispatch(7, '待发货')['duplicate'])
        self.assertEqual(dispatch(7, '已发货')['count'], 1)
        with self.assertRaises(ValueError):
            dispatch(7, '已取消')
        self.assertIsNone(secondary()['available'])
        self.assertEqual(self.draft('B', 10)['items'][0]['available'], 10)
        self.lock(self.draft('B', 10))
        with self.assertRaisesRegex(sqlite3.IntegrityError, '来源行'), self.db:
            trade.enter_order(self.db, dict(source_id='D1', order_no='1', group_code='B', sku=sku,
                              qty=1, ordered_on=self.day(0), status='待发货'))
        with self.db:
            result = trade.enter_order(self.db, dict(source_id='D2', order_no='2', group_code='B', sku=sku,
                              qty=1, ordered_on=self.day(0), status='已发货'))
            fulfillment.reverse_dispatch(self.db, dict(order_id=result['id'], ref='VERIFY-1',
                reason='错误测试记录', occurred_on=self.day(0), confirmed_unshipped=True, _actor='sales'))
        self.assertEqual(self.draft('B', 10)['items'][0]['available'], 10)
        with self.assertRaisesRegex(ValueError, '撤销'):
            plan.dispatch(self.db, 'A', sku, '2', source_id='D2', qty=1, status='待发货', actor_id=self.uid)
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?', (self.day(0),))
        with self.assertRaisesRegex(sqlite3.IntegrityError, '关闭'):
            plan.dispatch(self.db, 'A', sku, '2', source_id='D3', qty=1, status='待发货', actor_id=self.uid)

    def test_hold_default_and_owner_mismatch(self):
        sku = self.group('A')
        items = [dict(sku=sku, capacity=8)]
        review = self.draft('A', 8)
        with patch.object(catalog, 'now', return_value=self.now):
            hold = plan.hold(self.db, 'A', items, actor_id=self.uid, revision=review['revision'])
        self.assertEqual(hold['expires'], (self.now.replace(tzinfo=None)+dt.timedelta(minutes=15)).isoformat())
        stamp = self.now.strftime(catalog.TIME_FORMAT)
        with self.assertRaisesRegex(ValueError, '货主不一致'):
            catalog.merge_snapshot(None, dict(start=stamp, end=stamp, observed_at=stamp,
                rows=[item(1, 10), item(1, 100, quantityId=3, ownerId='902', warehouseId='3')]))
        base = self.snapshot['rows'][0]
        changed = dict(base, ownerId='902', quantityId='3', warehouseId='3')
        with self.assertRaisesRegex(ValueError, '不一致'):
            plan.alloc.validate_split([dict(quantity_id='3', capacity=8)], 8, base, {'3': changed})

    def split(self, code='A'):
        sku = self.group(code, start=0)
        items = [dict(sku=sku, capacity=10, parts=[dict(quantity_id='2', capacity=10)])]
        review = plan.preview(self.db, code, items, actor_id=self.uid)
        plan.confirm(self.db, code, items, actor_id=self.uid, revision=review['revision'])
        return sku

    def test_cancel_remaining_does_not_cancel_pending_or_shipped(self):
        sku = self.split()
        self.group('B', start=0)
        def stop(ref='cancel-1', actor=None):
            return plan.cancel_remaining(self.db, 'A', sku, '2', actor_id=actor or self.uid, request_id=ref)
        def send(ref, qty, status):
            return plan.dispatch(self.db, 'A', sku, '2', actor_id=self.uid, source_id=ref, qty=qty, status=status)
        send('P1', 4, '待发货')
        send('P2', 3, '待发货')
        with self.assertRaises(PermissionError):
            stop(actor=self.ids['preview'])
        self.assertEqual(stop()['released'], 3)
        with self.assertRaisesRegex(ValueError, '取消剩余'):
            send('P3', 1, '已发货')
        with self.assertRaisesRegex(ValueError, '其他请求'):
            stop('cancel-2')
        with self.assertRaisesRegex(ValueError, '不一致'):
            stop(actor=self.ids['owner'])
        self.proof('B', 3, False)
        self.proof('B', 3, False)
        self.assertEqual(self.draft('B', 3)['items'][0]['available'], 3)
        send('P1', 4, '已取消')
        self.assertEqual(self.draft('B', 7)['items'][0]['available'], 7)
        send('P2', 3, '已发货')
        self.assertIsNone(self.draft('B', 7)['items'][0]['available'])
        self.proof('B', 7, False)
        self.assertEqual(self.draft('B', 7)['items'][0]['available'], 7)
        again = stop()
        self.assertTrue(again['duplicate'])
        self.assertEqual((again['released'], again['count']), (3, 0))
        trace = self.db.execute("SELECT details FROM erp_trace WHERE action='inventory_plan.cancel_remaining' ORDER BY id").fetchall()
        self.assertEqual(len(trace), 2)
        self.assertIn('cancel-1', trace[0][0])
        with self.db:
            self.db.execute('UPDATE fin_control SET closed_through=?', (self.day(0),))
        with self.assertRaisesRegex(sqlite3.IntegrityError, '关闭'):
            stop()

    def test_protected_legacy_window_limits_and_unallocated_orders(self):
        sku = self.split()
        alias = self.group('B', start=0, alias=True)
        self.group('C', start=0, bound=False)
        self.assertFalse(self.draft('B', 10)['can_confirm'])
        for group, code in [('B',alias), ('C',sku)]:
            with self.assertRaisesRegex(sqlite3.IntegrityError, '单仓入口'), self.db:
                trade.enter_order(self.db, dict(source_id='O1', order_no='1', group_code=group, sku=code,
                                  qty=10, ordered_on=self.day(0), status='待发货'))
            with self.assertRaisesRegex(sqlite3.IntegrityError, '单仓入口'), self.db:
                fulfillment.set_limit(self.db, dict(group_code=group, sku=code, capacity=10))
        plan.cancel_remaining(self.db, 'A', sku, '2', actor_id=self.uid, request_id='cancel')
        self.lock(self.draft('B', 10))
        for group in ('A','B'):
            for data in [dict(starts_on=self.day(-2), ends_on=self.day(-1)),
                         dict(starts_at=self.day(0)+'T01:00', ends_on=self.day(4))]:
                with self.assertRaisesRegex(sqlite3.IntegrityError, '档期'), self.db:
                    promotions.update_window(self.db, dict(data, group_code=group))
        with self.assertRaisesRegex(sqlite3.IntegrityError, '单仓入口'), self.db:
            fulfillment.set_limit(self.db, dict(group_code='B', sku=alias, capacity=20))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM inv_permit').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
