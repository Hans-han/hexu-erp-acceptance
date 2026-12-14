"""Isolated MCP contract tests. No network or real credentials."""
import sqlite3
import threading
import unittest
from unittest.mock import patch

import ads
import qianchuan_mcp as m


DAY = '2025-11-12'


class MultiBatch(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:', isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        ads.init(self.db)
        self.ids = []
        self.batches = []
        self.calls = []
        self.reports = []
        self.fail = self.mismatch = None
        self.lock = threading.Lock()
        self.active = self.peak = 0
        transport = patch.object(m, 'connect', return_value=self.rpc)
        self.connect = transport.start()
        self.addCleanup(transport.stop)

    def bind(self, count):
        for _ in range(count):
            account = str(1810000000000000 + len(self.ids))
            self.ids.append(account)
            ads.account(self.db, dict(account_id=account, client='甲', wallet_id='W',start_date=DAY))

    def rpc(self, method, params, rpc_id):
        self.assertEqual(method, 'tools/call')
        with self.lock:
            self.calls.append(rpc_id)
        args = params['arguments']
        if params['name'] == m.INFO:
            batch = args['advertiser_ids']
            self.batches.append(batch)
            result = [dict(id=k, company='乙' if str(k)==self.mismatch else '甲') for k in reversed(batch)]
        else:
            self.assertEqual(params['name'], m.REPORT)
            self.assertEqual(args['fields'], ['stat_cost'])
            key = str(args['advertiser_id'])
            with self.lock:
                self.active += 1
                self.peak = max(self.active, self.peak)
                self.reports.append(key)
            try:
                if key == self.fail:
                    raise TimeoutError('do not show network details')
                result = dict(stat_cost='1.23')
            finally:
                with self.lock:
                    self.active -= 1
        return dict(structuredContent=dict(code=0, data=result))

    def execute(self, action='sync', ids=None):
        config = dict(channel='qianchuan_mcp', account_ids=ids or [])
        return m.run(self.db, config, 'mock', action, DAY)

    def test_200_staged_then_idempotent(self):
        self.bind(200)
        self.assertEqual(self.execute()['inserted'], 200)
        self.assertEqual(list(map(len, self.batches)), [50] * 4)
        self.assertCountEqual(self.reports, self.ids)
        self.assertEqual(len(set(self.calls)), 204)
        self.assertLessEqual(self.peak, 3)
        self.connect.assert_called_once()
        self.assertEqual(self.execute()['duplicates'], 200)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM ad_spend').fetchone()[0], 0)

    def test_test_preview_and_scope(self):
        self.bind(51)
        self.assertEqual(self.execute('test')['pending'], 0)
        self.assertEqual(self.reports, [])
        self.assertEqual(list(map(len, self.batches)), [50, 1])
        self.assertEqual(self.execute('preview')['cost_cents'], 51*123)
        self.assertEqual(m.stage.list_daily(self.db, DAY), [])
        self.reports.clear()
        self.assertEqual(self.execute(ids=self.ids[-2:])['inserted'], 2)
        self.assertCountEqual(self.reports, self.ids[-2:])

    def test_scope_overflow_stops_before_request(self):
        self.bind(201)
        for ids in ([], self.ids[:51]):
            with self.assertRaises(m.CenterError):
                self.execute(ids=ids)
        self.connect.assert_not_called()

    def test_mismatch_in_last_batch_prevents_any_spend_read(self):
        self.bind(101)
        self.mismatch = self.ids[-1]
        with self.assertRaisesRegex(m.CenterError, '3/3.*主体'):
            self.execute()
        self.assertEqual(self.reports, [])
        self.assertEqual(m.stage.list_daily(self.db, DAY), [])

    def test_late_timeout_stops_and_does_not_commit(self):
        self.bind(101)
        self.fail = self.ids[50]
        with self.assertRaisesRegex(m.CenterError, '2/3.*0050') as error:
            self.execute()
        self.assertNotIn('network details', str(error.exception))
        self.assertLessEqual(len(self.reports), 53)
        self.assertEqual(m.stage.list_daily(self.db, DAY), [])

    def test_conflict_in_last_batch_rolls_back_prior_inserts(self):
        self.bind(51)
        m.stage.apply_daily(self.db, [dict(day=DAY, advertiser_id=self.ids[-1], cost_cents=0)])
        with self.assertRaisesRegex(m.CenterError, '冲突'):
            self.execute()
        self.assertEqual([r['cost_cents'] for r in m.stage.list_daily(self.db, DAY)], [0])
        self.assertFalse(self.db.in_transaction)
