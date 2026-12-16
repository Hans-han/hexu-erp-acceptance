"""Exercise the single-purpose signal and worker receipt without a remote API."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import stock_refresh as jobs
import test_ui_preview


class RefreshTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.signal = root / 'signal'
        self.signal.touch()
        self.catalog = root / 'catalog.json'
        self.receipt = jobs._receipt(self.catalog)
        env = patch.dict(os.environ, ERP_JKY_REFRESH_SIGNAL=str(self.signal),
                         ERP_JKY_INVENTORY_FILE=str(self.catalog))
        env.start()
        self.addCleanup(env.stop)

    def test_a_read_does_not_start_work_or_queue_again(self):
        self.assertEqual(jobs.status()['state'], 'idle')
        self.assertEqual(self.signal.read_bytes(), b'')
        self.assertEqual(jobs.status(request=True)['state'], 'queued')
        mark = self.signal.stat().st_mtime_ns
        self.assertEqual(jobs.status(request=True)['state'], 'queued')
        def collect():
            self.assertEqual(jobs.status(request=True)['state'], 'running')
            return 'complete'
        jobs.track(self.catalog, collect)
        self.assertEqual(jobs.status()['state'], 'complete')
        self.assertGreater(jobs.status(request=True)['retry_after'], 0)
        self.assertEqual(self.signal.stat().st_mtime_ns, mark)
        self.assertEqual(self.receipt.stat().st_mode & 0o777, 0o640)
        with patch.object(jobs.time, 'time_ns', return_value=time.time_ns()+100*10**9):
            self.assertEqual(jobs.status(request=True)['state'], 'queued')

    def test_no_ack_or_stuck_worker_cannot_claim_old_success(self):
        old = time.time_ns() - 3600 * 10**9
        self.receipt.write_text(json.dumps(dict(start=old, at=old, state='complete')))
        self.assertEqual(jobs.status(request=True)['state'], 'queued')
        with patch.object(jobs.time, 'time_ns', return_value=time.time_ns()+60*10**9):
            self.assertEqual(jobs.status()['state'], 'failed')
        self.receipt.write_text(json.dumps(dict(start=old, at=old, state='running')))
        self.signal.write_bytes(b'')
        self.assertEqual(jobs.status()['state'], 'failed')

    def test_overlapping_schedule_completes_the_manual_request(self):
        self.signal.write_bytes(b'1')
        mark = self.signal.stat().st_mtime_ns
        self.receipt.write_text(json.dumps(dict(start=mark-10, at=mark+10, state='partial')))
        self.assertEqual(jobs.status()['state'], 'partial')

    def test_failures_never_echo_service_details(self):
        def fail():
            raise RuntimeError('worker exception text')
        with self.assertRaises(RuntimeError):
            jobs.track(self.catalog, fail)
        self.assertNotIn('exception', self.receipt.read_text())
        self.assertEqual(jobs.status()['state'], 'failed')
        for state in ('partial', 'pending', 'expired', 'recent', 'unverified'):
            jobs.track(self.catalog, lambda: state)
            self.assertEqual(jobs.status()['state'], state)

    def test_missing_signal_invalid_receipt_and_symlink_fail_closed(self):
        self.receipt.write_text('{}')
        with self.assertRaises(ValueError):
            jobs.status(request=True)
        self.signal.unlink()
        with self.assertRaises(FileNotFoundError):
            jobs.status(request=True)
        self.signal.symlink_to(self.receipt)
        with self.assertRaises(ValueError):
            jobs.status(request=True)
        self.assertEqual(self.receipt.read_text(), '{}')


class RefreshRouteTests(unittest.TestCase):
    # Reuse the temporary local users and DB without importing any business records.
    setUp = test_ui_preview.PreviewSuite.setUp
    login = test_ui_preview.PreviewSuite.login

    def test_stock_refresh_is_fixed_csrf_protected_and_staff_only(self):
        signal = self.feed.with_name('refresh')
        signal.touch()
        endpoint = '/api/stock-refresh'
        staff = self.login('reader')
        self.assertEqual(staff.call(endpoint, {})[0], 403)
        with patch.dict(os.environ, ERP_JKY_REFRESH_SIGNAL=str(signal),
                        ERP_JKY_INVENTORY_FILE=str(self.feed.with_name('stock.json'))):
            self.assertEqual(test_ui_preview.Browser().call(endpoint, {})[0], 401)
            for name in ('client', 'other', 'limited'):
                user = self.login(name)
                self.assertFalse(user.call('/api/session')[1]['can_refresh_stock'])
                self.assertEqual(user.call(endpoint)[0], 403)
                self.assertEqual(user.call(endpoint, {})[0], 403)
            self.assertTrue(staff.call('/api/session')[1]['can_refresh_stock'])
            self.assertEqual(staff.call(endpoint, {}, csrf=False)[0], 403)
            self.assertEqual(staff.call(endpoint, {'sku': 'test'})[0], 400)
            self.assertEqual(staff.call(endpoint + '?warehouse=123')[0], 400)
            self.assertEqual(self.login('owner').call(endpoint)[1]['state'], 'idle')
            self.assertEqual(signal.read_bytes(), b'')
            self.assertEqual(staff.call(endpoint, {})[1]['state'], 'queued')
            self.assertEqual(signal.read_bytes(), b'1')
            signal.unlink()
            self.assertEqual(staff.call(endpoint, {})[0], 503)
