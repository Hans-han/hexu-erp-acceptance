"""Synthetic fixtures, local files and mocked bot calls only."""
from argparse import Namespace
from datetime import timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import inventory_catalog as inv
import stock_alerts as worker
import stock_alert_lark as adapter
from test_inventory_catalog import item


def row(i, available, **updates):
    base = item(i, available, currentQuantity=max(available, 0), lockedQuantity=max(-available, 0))
    return dict(base, **updates)


def snapshot(*rows):
    stamp = (inv.now() - timedelta(seconds=40)).strftime(inv.TIME_FORMAT)
    return inv.hot_refresh(inv.merge_snapshot(None,
        dict(start=stamp, end=stamp, observed_at=stamp, rows=list(rows))),
        lambda params: {'code': 200, 'result': {'data': {'goodsStockQuantity': [
            r for r in rows if r['skuBarcode'] in params['skuBarcode'].split(',')]}}})


def run(**kw):
    args = dict(example=False, check=False, status=False, resolve=None, event_id=None, preview=False, once=False)
    return worker.run(Namespace(**dict(args, **kw)))


def text(card):
    return json.dumps(card, ensure_ascii=False)


class Events(unittest.TestCase):
    def test_one_digest_scope_and_changes(self):
        data = snapshot(row(1, 9), row(2, 500), row(3, -1))
        first, message = worker.project({}, data, 'https://example.org')
        self.assertIn('新增 2 款', text(message))
        self.assertNotIn('测试商品 2', text(message))
        self.assertEqual('red', message['header']['template'])
        self.assertFalse(message['config']['enable_forward'])
        self.assertIn('https://example.org/#stock-alerts', text(message))
        self.assertNotIn('测试商品', text(first))
        self.assertEqual((first, None), worker.project(first, data, ''))
        second, same = worker.project(first, snapshot(row(1, 7), row(3, -3)), '')
        self.assertIsNone(same)
        third, worse = worker.project(second, snapshot(row(1, -3), row(3, -3)), '')
        self.assertIn('升级 1 款', text(worse))
        healthy = snapshot(row(1, 15))
        waiting, message = worker.project(third, healthy, '')
        self.assertIsNone(message)
        self.assertEqual((waiting, None), worker.project(waiting, healthy, ''))
        healthy['end'] = (inv.ts(healthy['end']) + timedelta(seconds=1)).strftime(inv.TIME_FORMAT)
        resolved, message = worker.project(waiting, healthy, '')
        self.assertIn('恢复 1 款', text(message))
        self.assertEqual('green', message['header']['template'])
        self.assertEqual(len(resolved['active']), 1)  # absent is not recovered
        again_data = snapshot(row(1, 1))
        again_data['end'] = healthy['end']
        _, again = worker.project(resolved, again_data, '')
        self.assertIn('新增 1 款', text(again))
        self.assertEqual('orange', again['header']['template'])

    def test_transient_changes_do_not_spam(self):
        initial, _ = worker.project({}, snapshot(row(1, -5)), '')
        for n in (8, -4, 11, 10, 11, -6):
            initial, alert = worker.project(initial, snapshot(row(1, n)), '')
            self.assertIsNone(alert)

    def test_omitted_warehouse_zero_or_unverified_is_not_recovery(self):
        other = row(2, -3, skuId=row(1, 15)['skuId'], skuBarcode=row(1, 15)['skuBarcode'])
        first, alert = worker.project({}, snapshot(row(1, 15), other), '')
        self.assertIn('合计可用 12', text(alert))
        self.assertEqual('orange', alert['header']['template'])
        incomplete = snapshot(row(1, 15), dict(other, useQuantity=2, currentQuantity=2, lockedQuantity=0))
        incomplete['hot_check']['verified_ids'] = []
        for reading in [snapshot(row(1, 15)), snapshot(row(1, 0)), incomplete]:
            after, card = worker.project(first, reading, '')
            self.assertIsNone(card)
            self.assertEqual(after['active'], first['active'])

    def test_healthy_source_interruption_and_recovery(self):
        data = snapshot(row(0, 30))
        baseline, message = worker.project({}, data, '')
        self.assertIsNone(message)
        self.assertEqual(worker.project(baseline, 'busy', ''), (baseline, None))
        problem, card = worker.project(baseline, 'unavailable', '')
        self.assertIn('请检查库存同步', text(card))
        self.assertNotIn('测试商品', text(card))
        self.assertEqual(worker.project(problem, 'unavailable', ''), (problem, None))
        normal, card = worker.project(problem, data, '')
        self.assertIn('库存同步恢复', text(card))
        self.assertEqual(normal, baseline)
        _, warning = worker.project(dict(normal, end='2999-01-01 00:00:00'), data, '')
        self.assertIn('请检查库存同步', text(warning))

    def test_four_rows_max_many_alerts_and_no_markdown(self):
        report = snapshot(*(row(i, -3, goodsName='[示例](url) <at>') for i in range(30)))
        _, card = worker.project({}, report, '')
        self.assertEqual(text(card).count('<at>'), 4)
        self.assertNotIn('markdown', text(card))
        self.assertIn('新增 30 款', text(card))


class LocalWorker(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / 'catalog.json'
        self.state = Path(tmp.name) / 'worker'
        self.owner = worker.digest(row(1, 5)['ownerId'])
        self.chat = 'oc_' + 'a' * 32
        env = patch.dict(os.environ, {
            'ERP_JKY_INVENTORY_FILE': str(self.file),
            'ERP_STOCK_FEISHU_STATE': str(self.state),
            'ERP_STOCK_FEISHU_OWNER_SHA256': self.owner,
            'ERP_STOCK_FEISHU_ORIGIN': 'https://example.org',
            'ERP_STOCK_FEISHU_APP_ID': 'cli_syntheticapp',
            'ERP_STOCK_FEISHU_CHAT_ID': self.chat,
            'ERP_STOCK_FEISHU_ENABLED': '1',
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.report = snapshot(row(1, -3))
        inv.publish(self.file, self.report)
        self.stamp = time.time_ns()
        self.ack = dict(start=self.stamp - 50 * 10**9, at=self.stamp, state='complete')
        self.receipt = worker._receipt(self.file)
        self.receipt.write_text(json.dumps(self.ack))
        checks = patch.object(adapter, 'preflight')
        sends = patch.object(adapter, 'send_card', return_value='om_accepted')
        self.checks = checks.start()
        self.sends = sends.start()
        self.addCleanup(checks.stop)
        self.addCleanup(sends.stop)

    def test_fresh_complete_authorized_source_only(self):
        self.assertIsInstance(worker.snapshot(self.file, self.owner, self.stamp), dict)
        self.assertEqual('unavailable', worker.snapshot(self.file, 'wrong', self.stamp))
        self.assertEqual('unavailable', worker.snapshot(self.file, self.owner, self.stamp + 14401 * 10**9))
        for state in ['expired', 'pending', 'unverified', 'partial', 'failed', 'running']:
            self.receipt.write_text(json.dumps(dict(self.ack, state=state)))
            self.assertEqual('busy' if state == 'running' else 'unavailable',
                             worker.snapshot(self.file, self.owner, self.stamp))
        with patch.object(worker, '_read_receipt', side_effect=[self.ack, dict(self.ack, state='running')]):
            self.assertEqual('busy', worker.snapshot(self.file, self.owner, self.stamp))
        self.receipt.write_text(json.dumps(dict(self.ack, start=self.stamp)))
        self.assertEqual('unavailable', worker.snapshot(self.file, self.owner, self.stamp))
        self.receipt.write_text(json.dumps(dict(self.ack, state='recent')))
        self.assertIsInstance(worker.snapshot(self.file, self.owner, self.stamp), dict)
        self.file.write_text('{}')
        self.assertEqual('unavailable', worker.snapshot(self.file, self.owner, self.stamp))

    def test_readonly_and_fail_closed(self):
        self.assertEqual(run(preview=True)['stats']['alerts'], 1)
        self.assertNotIn('测试商品', text(run(example=True)))
        self.checks.assert_not_called()
        self.sends.assert_not_called()
        self.assertFalse(self.state.exists())
        for k, v in [('ENABLED', '0'), ('CHAT_ID', ''), ('ORIGIN', 'https://example.org?token=secret')]:
            with patch.dict(os.environ, {'ERP_STOCK_FEISHU_' + k: v}), self.assertRaises(ValueError):
                run(once=True)
        with patch.dict(os.environ, {'ERP_DEMO': '1'}), self.assertRaises(ValueError):
            run(once=True)
        self.assertEqual(run(check=True)['status'], 'dry-run')
        self.sends.assert_called_once()
        self.assertTrue(self.sends.call_args.kwargs['dry_run'])
        self.assertNotIn('测试商品', text(self.sends.call_args.args[1]))

    def test_commit_and_restart_or_change_group(self):
        self.assertEqual(run(once=True)['status'], 'accepted')
        self.assertEqual(run(once=True)['status'], 'quiet')
        self.assertEqual(run(status=True)['last']['message_id'], 'om_accepted')
        self.sends.assert_called_once()
        self.checks.assert_called_once_with('cli_syntheticapp', self.chat)
        with patch.dict(os.environ, {'ERP_STOCK_FEISHU_CHAT_ID': 'oc_' + 'b' * 32}):
            self.assertEqual(run(once=True)['status'], 'accepted')
        self.assertEqual(self.sends.call_count, 2)
        self.assertEqual(run(once=True)['status'], 'quiet')

    def test_rotating_snapshot_during_group_check(self):
        self.checks.side_effect = lambda *args: self.receipt.write_text(json.dumps(dict(self.ack, state='failed')))
        self.assertEqual(run(once=True)['status'], 'busy')
        self.sends.assert_not_called()
        self.assertIsNone(run(status=True)['pending'])

    def test_preflight_failure_does_not_consume_alarm(self):
        self.checks.side_effect = ValueError('not verified')
        with self.assertRaises(ValueError):
            run(once=True)
        self.sends.assert_not_called()
        self.assertIsNone(run(status=True)['pending'])
        self.checks.side_effect = None
        self.assertEqual(run(once=True)['status'], 'accepted')

    def test_ambiguous_receipt_requires_explicit_reconciliation(self):
        self.sends.side_effect = ValueError('no confirmation')
        for _ in range(2):
            with self.assertRaises(ValueError):
                run(once=True)
        self.sends.assert_called_once()
        event = run(status=True)['pending']
        self.assertEqual(event, self.sends.call_args.args[2])
        with self.assertRaises(ValueError):
            run(resolve='received', event_id='wrong')
        self.sends.side_effect = None
        run(resolve='received', event_id=event)
        self.assertEqual(run(once=True)['status'], 'quiet')
        self.sends.assert_called_once()

    def test_parallel_process_and_rejected_message(self):
        def blocked(*args):
            with self.assertRaises(BlockingIOError):
                run(once=True)
            raise ValueError('rejected')
        self.sends.side_effect = blocked
        with self.assertRaises(ValueError):
            run(once=True)
        run(resolve='not-received', event_id=run(status=True)['pending'])
        self.sends.side_effect = None
        self.assertEqual(run(once=True)['status'], 'accepted')
        self.assertEqual(self.sends.call_count, 2)
