"""Offline security and contract tests for marketing_oauth.py."""
import io
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import marketing_oauth as mo


class FakeResponse(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status


class DummyWFile(io.BytesIO):
    pass


def dispatch_http(service, method, path):
    """Exercise CallbackHandler in-memory without binding a TCP port."""
    handler_cls = mo.make_handler(service)
    handler = handler_cls.__new__(handler_cls)
    handler.path = path
    handler.request_version = 'HTTP/1.1'
    handler.command = method
    handler.headers = {}
    handler.rfile = io.BytesIO()
    handler.wfile = DummyWFile()
    sent = {'status': None, 'headers': []}

    def send_response(code, message=None):
        sent['status'] = code

    def send_header(k, v):
        sent['headers'].append((k.lower(), v))

    def end_headers():
        pass

    handler.send_response = send_response
    handler.send_header = send_header
    handler.end_headers = end_headers
    if hasattr(handler, 'do_' + method):
        getattr(handler, 'do_' + method)()
    else:
        handler.send_error(501, 'Unsupported method')
    return sent['status'], dict(sent['headers']), handler.wfile.getvalue().decode('utf-8')


class MarketingOAuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config_path = self.root / 'app.json'
        self.state_dir = self.root / 'state'
        self.secret = 'test-app-secret-xyz'
        self.app_id = 123456789
        self._write_config(self.app_id, self.secret)
        self.service = mo.OAuthService(self.config_path, self.state_dir)

        https_patch = patch('marketing_oauth.http.client.HTTPSConnection')
        self.https = https_patch.start()
        self.addCleanup(https_patch.stop)
        self.https.return_value.getresponse.side_effect = AssertionError('unexpected network call')

    def _write_config(self, app_id, secret, mode=0o640):
        self.config_path.write_text(json.dumps({'app_id': app_id, 'secret': secret}), encoding='utf-8')
        os.chmod(self.config_path, mode)

    def _ok_token_response(self, access='acc-tok-1', refresh='ref-tok-1'):
        return FakeResponse(json.dumps({
            'code': 0,
            'message': 'OK',
            'data': {
                'access_token': access,
                'refresh_token': refresh,
                'expires_in': 86400,
                'refresh_token_expires_in': 2592000,
            },
        }).encode('utf-8'))

    def test_unconfigured_service_available_and_safe_failure(self):
        self.config_path.unlink()
        st = self.service.status()
        self.assertFalse(st['configured'])
        self.assertFalse(st['has_credentials'])
        with self.assertRaises(mo.OAuthError):
            self.service.begin()
        status, headers, body = dispatch_http(self.service, 'GET', '/auth/oceanengine/callback')
        self.assertEqual(status, 200)
        self.assertEqual(headers['cache-control'], 'no-store')
        self.assertEqual(headers['referrer-policy'], 'no-referrer')
        self.assertEqual(headers['content-security-policy'], "default-src 'none'")
        self.assertNotIn('app_id', body)

        status, _, body = dispatch_http(self.service, 'GET', '/auth/oceanengine/callback?state=' + ('a' * 64) + '&auth_code=xyz')
        self.assertEqual(status, 400)
        self.assertNotIn('xyz', body)
        self.https.assert_not_called()

    def test_other_paths_methods_and_send_error_safe(self):
        for method, path, expected in [
            ('POST', '/auth/oceanengine/callback', 405),
            ('PUT', '/auth/oceanengine/callback', 405),
            ('HEAD', '/auth/oceanengine/callback', 405),
            ('TRACE', '/auth/oceanengine/callback', 501),
            ('GET', '/status', 404),
            ('GET', '/auth/oceanengine/callback/extra', 404),
            ('GET', '/auth/oceanengine/callback?' + ('x=' + 'a' * 1600), 400),
            ('GET', 'http://[::1/bad', 400),
        ]:
            status, headers, body = dispatch_http(self.service, method, path)
            self.assertEqual(status, expected)
            self.assertEqual(headers['cache-control'], 'no-store')
            self.assertEqual(headers['referrer-policy'], 'no-referrer')
            self.assertEqual(headers['x-content-type-options'], 'nosniff')
            self.assertEqual(headers['content-security-policy'], "default-src 'none'")
            self.assertNotIn('TRACE', body)
            self.assertNotIn('aaaa', body)

    def test_begin_callback_success_and_replay_rejected(self):
        state = self.service.begin()
        self.assertEqual(len(state), 64)
        pending_raw = (self.state_dir / 'pending.json').read_text(encoding='utf-8')
        self.assertNotIn(state, pending_raw)
        self.assertEqual(stat.S_IMODE((self.state_dir / 'pending.json').lstat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.state_dir.lstat().st_mode), 0o700)

        conn = self.https.return_value
        conn.getresponse.side_effect = None
        conn.getresponse.return_value = self._ok_token_response('acc-1', 'ref-1')
        status, headers, body = dispatch_http(
            self.service, 'GET', f'/auth/oceanengine/callback?state={state}&auth_code=code-1&app_id={self.app_id}'
        )
        self.assertEqual(status, 303)
        self.assertEqual(headers['location'], '/auth/oceanengine/callback')
        self.assertEqual(body, '')
        self.https.assert_called_once_with('api.oceanengine.com', timeout=10)
        args, kwargs = conn.request.call_args
        self.assertEqual(args, ('POST', '/open_api/oauth2/access_token/'))
        sent = json.loads(kwargs['body'])
        self.assertEqual(sent, {'app_id': self.app_id, 'secret': self.secret, 'auth_code': 'code-1'})

        conn.request.reset_mock()
        status2, _, _ = dispatch_http(
            self.service, 'GET', f'/auth/oceanengine/callback?state={state}&auth_code=code-2'
        )
        self.assertEqual(status2, 400)
        conn.request.assert_not_called()

        st = self.service.status()
        self.assertTrue(st['configured'])
        self.assertTrue(st['has_credentials'])
        self.assertFalse(st['pending'])
        st_json = json.dumps(st)
        self.assertNotIn('acc-1', st_json)
        self.assertNotIn('ref-1', st_json)
        self.assertNotIn(self.secret, st_json)

    def test_wrong_or_old_state_does_not_cancel_active_pending_state(self):
        s_old = self.service.begin()
        s_new = self.service.begin()
        self.assertNotEqual(s_old, s_new)

        # Old state and wrong state must be rejected WITHOUT removing s_new
        for bad_state in (s_old, '0' * 64):
            st, _, _ = dispatch_http(self.service, 'GET', f'/auth/oceanengine/callback?state={bad_state}&auth_code=c1')
            self.assertEqual(st, 400)
        self.https.assert_not_called()
        self.assertTrue((self.state_dir / 'pending.json').exists())

        # Now the valid active s_new must still succeed!
        conn = self.https.return_value
        conn.getresponse.side_effect = None
        conn.getresponse.return_value = self._ok_token_response('acc-new', 'ref-new')
        st, _, _ = dispatch_http(self.service, 'GET', f'/auth/oceanengine/callback?state={s_new}&auth_code=c-new')
        self.assertEqual(st, 303)
        conn.request.assert_called_once()

    def test_unlink_failure_blocks_upstream_call(self):
        state = self.service.begin()
        with patch.object(Path, 'unlink', side_effect=OSError('permission denied')):
            st, _, _ = dispatch_http(self.service, 'GET', f'/auth/oceanengine/callback?state={state}&auth_code=c1')
        self.assertEqual(st, 400)
        self.https.assert_not_called()

    def test_expired_state_rejected(self):
        s3 = self.service.begin()
        with patch('marketing_oauth._now', return_value=int(time.time()) + 601):
            status, _, _ = dispatch_http(self.service, 'GET', f'/auth/oceanengine/callback?state={s3}&auth_code=c3')
            self.assertEqual(status, 400)
        self.https.assert_not_called()

    def test_concurrent_callbacks_only_consume_once(self):
        state = self.service.begin()
        conn = self.https.return_value
        conn.getresponse.side_effect = None
        conn.getresponse.return_value = self._ok_token_response('acc-conc', 'ref-conc')
        results = []
        barrier = threading.Barrier(2)

        def worker():
            barrier.wait()
            st, _, _ = dispatch_http(self.service, 'GET', f'/auth/oceanengine/callback?state={state}&auth_code=code-c')
            results.append(st)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        self.assertEqual(sorted(results), [303, 400])
        conn.request.assert_called_once()

    def test_invalid_inputs_wrong_app_and_duplicate_params(self):
        state = self.service.begin()
        bad_queries = [
            f'state={state}&state={state}&auth_code=c1',
            f'state={state}&auth_code=c1&auth_code=c2',
            f'state={state}',
            'auth_code=c1',
            f'state={state}&auth_code=',
            f'state={state}&auth_code=c1&extra=1',
            f'state={state}&auth_code=c1&app_id=999999',
            f'state={state}&auth_code=c1&app_id=notanint',
            'state=not-hex-64&auth_code=c1',
            f'state={state}&auth_code=bad<script>',
            '&'.join(f'k{i}=v' for i in range(12)),
        ]
        for q in bad_queries:
            status, _, body = dispatch_http(self.service, 'GET', '/auth/oceanengine/callback?' + q)
            self.assertEqual(status, 400)
            self.assertNotIn(state, body)
        self.https.assert_not_called()

    def test_upstream_failure_and_huge_expires_in_preserve_tokens(self):
        s1 = self.service.begin()
        conn = self.https.return_value
        conn.getresponse.side_effect = None
        conn.getresponse.return_value = self._ok_token_response('acc-orig', 'ref-orig')
        status, _, _ = dispatch_http(self.service, 'GET', f'/auth/oceanengine/callback?state={s1}&auth_code=c1')
        self.assertEqual(status, 303)

        for bad_resp in (
            FakeResponse(b'secret-leak-check', status=500),
            FakeResponse(json.dumps({'code': 40001, 'message': self.secret}).encode('utf-8')),
            FakeResponse(json.dumps({'code': 0, 'data': {'access_token': 'a', 'refresh_token': 'r', 'expires_in': 'bad', 'refresh_token_expires_in': 10}}).encode('utf-8')),
            FakeResponse(json.dumps({'code': 0, 'data': {'access_token': 'a', 'refresh_token': 'r', 'expires_in': 10**15, 'refresh_token_expires_in': 10}}).encode('utf-8')),
        ):
            s_cur = self.service.begin()
            conn.getresponse.return_value = bad_resp
            st, _, body = dispatch_http(self.service, 'GET', f'/auth/oceanengine/callback?state={s_cur}&auth_code=c-bad')
            self.assertEqual(st, 400)
            self.assertNotIn(self.secret, body)
            self.assertFalse((self.state_dir / 'pending.json').exists())

        tokens = json.loads((self.state_dir / 'tokens.json').read_text(encoding='utf-8'))
        self.assertEqual(tokens['access_token'], 'acc-orig')
        self.assertEqual(tokens['refresh_token'], 'ref-orig')

    def test_refresh_and_app_isolation(self):
        s1 = self.service.begin()
        conn = self.https.return_value
        conn.getresponse.side_effect = None
        conn.getresponse.return_value = self._ok_token_response('acc-1', 'ref-1')
        dispatch_http(self.service, 'GET', f'/auth/oceanengine/callback?state={s1}&auth_code=c1')

        conn.getresponse.return_value = self._ok_token_response('acc-2', 'ref-2')
        res = self.service.refresh()
        self.assertIn('access_expires_at', res)
        tokens = json.loads((self.state_dir / 'tokens.json').read_text(encoding='utf-8'))
        self.assertEqual(tokens['access_token'], 'acc-2')
        self.assertEqual(tokens['refresh_token'], 'ref-2')

        self._write_config(987654321, 'other-secret')
        self.assertFalse(self.service.status()['has_credentials'])
        with self.assertRaises(mo.OAuthError):
            self.service.refresh()

    def test_status_handles_corrupt_state_safely_and_permissions_enforced(self):
        self.service.begin()
        (self.state_dir / 'tokens.json').write_text('{corrupt', encoding='utf-8')
        os.chmod(self.state_dir / 'tokens.json', 0o600)
        st = self.service.status()
        self.assertTrue(st['configured'])
        self.assertFalse(st['has_credentials'])

        os.chmod(self.config_path, 0o644)
        st2 = self.service.status()
        self.assertFalse(st2['configured'])
        with self.assertRaises(mo.OAuthError):
            self.service.begin()

        self._write_config(self.app_id, self.secret, mode=0o640)
        os.chmod(self.state_dir, 0o755)
        with self.assertRaises(mo.OAuthError):
            self.service.status()

        os.chmod(self.state_dir, 0o700)
        lock_file = self.state_dir / 'oauth.lock'
        lock_file.unlink(missing_ok=True)
        lock_file.symlink_to('/tmp/nonexistent-target')
        with self.assertRaises(mo.OAuthError):
            self.service.begin()

    def test_qianchuan_callback_optional_group_and_marketing_unchanged(self):
        from urllib.parse import quote
        from oauth_profile import get_profile

        qc_profile = get_profile('qianchuan')
        valid_scope = quote('[200000005,20111100]', safe='')
        state_mkt = self.service.begin()
        # Marketing mode must still reject the qianchuan extra group
        st_mkt, _, _ = dispatch_http(
            self.service,
            'GET',
            f'/auth/oceanengine/callback?state={state_mkt}&auth_code=c1&material_auth_status=0&uid=12345&scope={valid_scope}',
        )
        self.assertEqual(st_mkt, 400)
        self.https.assert_not_called()

        # Switch to qianchuan profile
        with patch.object(mo, '_PROFILE', qc_profile), patch.object(mo, 'CALLBACK_PATH', qc_profile.callback_path):
            conn = self.https.return_value
            conn.getresponse.side_effect = None
            conn.getresponse.return_value = self._ok_token_response('qc-acc', 'qc-ref')

            # Valid full group (with app_id and reversed scope order)
            state1 = self.service.begin()
            st1, headers1, _ = dispatch_http(
                self.service,
                'GET',
                f'/auth/qianchuan/callback?state={state1}&auth_code=qc-c1&app_id={self.app_id}&material_auth_status=0&uid=98765432101234567890&scope={valid_scope}',
            )
            self.assertEqual(st1, 303)
            self.assertEqual(headers1['location'], '/auth/qianchuan/callback')
            args, kwargs = conn.request.call_args
            self.assertEqual(args, ('POST', '/open_api/oauth2/access_token/'))
            sent = json.loads(kwargs['body'])
            self.assertEqual(sent, {
                'app_id': self.app_id,
                'secret': self.secret,
                'auth_code': 'qc-c1',
                'grant_type': 'auth_code',
            })
            tokens = json.loads((self.state_dir / 'tokens.json').read_text(encoding='utf-8'))
            self.assertNotIn('uid', tokens)
            self.assertNotIn('scope', tokens)
            self.assertNotIn('material_auth_status', tokens)

            # Replay with same state must still fail
            conn.request.reset_mock()
            st_replay, _, _ = dispatch_http(
                self.service,
                'GET',
                f'/auth/qianchuan/callback?state={state1}&auth_code=qc-c2&material_auth_status=0&uid=123&scope={valid_scope}',
            )
            self.assertEqual(st_replay, 400)
            conn.request.assert_not_called()

            # Valid without optional group
            state2 = self.service.begin()
            conn.getresponse.return_value = self._ok_token_response('qc-acc-2', 'qc-ref-2')
            st2, _, _ = dispatch_http(
                self.service,
                'GET',
                f'/auth/qianchuan/callback?state={state2}&auth_code=qc-c3',
            )
            self.assertEqual(st2, 303)

            # Partial group, invalid values, unknown params must all be rejected
            state3 = self.service.begin()
            bad_qc_queries = [
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123',
                f'state={state3}&auth_code=c&uid=123&scope={valid_scope}',
                f'state={state3}&auth_code=c&material_auth_status=0&scope={valid_scope}',
                f'state={state3}&auth_code=c&material_auth_status=1&uid=123&scope={valid_scope}',
                f'state={state3}&auth_code=c&material_auth_status=0&uid=abc&scope={valid_scope}',
                f'state={state3}&auth_code=c&material_auth_status=0&uid=' + ('1' * 21) + f'&scope={valid_scope}',
                f'state={state3}&auth_code=c&material_auth_status=0&uid=&scope={valid_scope}',
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123&scope=' + quote('[20111100,20111100]', safe=''),
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123&scope=' + quote('[20111100]', safe=''),
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123&scope=' + quote('[20111100,200000005,1]', safe=''),
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123&scope=' + quote('["20111100","200000005"]', safe=''),
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123&scope=' + quote('[true,200000005]', safe=''),
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123&scope=notjson',
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123&scope={valid_scope}&extra=1',
                f'state={state3}&auth_code=c&material_auth_status=0&uid=123&scope={valid_scope}&app_id=999999',
            ]
            conn.request.reset_mock()
            for q in bad_qc_queries:
                st_bad, _, _ = dispatch_http(self.service, 'GET', '/auth/qianchuan/callback?' + q)
                self.assertEqual(st_bad, 400, f'expected 400 for {q}')
            conn.request.assert_not_called()
