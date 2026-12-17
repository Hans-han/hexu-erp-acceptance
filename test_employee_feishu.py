"""Simulated two-device Feishu pairing. Never contacts a tenant."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
from threading import Barrier
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import employee_feishu as link
import server


APP, ORIGIN, TENANT = 'cli_synthetic', 'https://erp.example.org', 'tenantone'
IDENTITY = dict(tenant_key=TENANT, open_id='ou_example', name='员工某某')


class Pairing(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, {
            'ERP_DB': root.name + '/test.sqlite', 'ERP_ADMIN_PASSWORD': 'Testing-only-12345',
            'ERP_SECURE_COOKIE': '1', 'ERP_DEMO': '0', 'ERP_COMPACT_ONLY': '1',
            'ERP_EMPLOYEE_FEISHU_APP_ID': APP, 'ERP_EMPLOYEE_FEISHU_TENANT_KEY': TENANT,
            'ERP_EMPLOYEE_FEISHU_ORIGIN': ORIGIN, 'ERP_EMPLOYEE_FEISHU_APP_SECRET': 'only-a-fixture',
        }, clear=True)
        env.start()
        self.addCleanup(env.stop)
        tls = patch('http.client.HTTPSConnection')
        self.tls = tls.start()
        self.addCleanup(tls.stop)
        with patch.object(server, 'HASH_ROUNDS', 100):
            server.initialize()
        self.db = server.connect()
        self.addCleanup(self.db.close)
        link.init(self.db)
        link.init(self.db)
        self.sessions = {}
        with self.db:
            for i, name in enumerate(('alice', 'bob', 'preview', 'machine', 'scoped', 'buyer'), 2):
                self.db.execute('INSERT INTO erp_users VALUES(?,?,?,?)', (i, name, 'unused', 'editor'))
                self.new_session(name, i)
            self.db.execute("INSERT INTO staff_ad_scopes VALUES(6,1,1)")
            self.db.execute("INSERT INTO portal_clients VALUES(1,'buyer')")
            self.db.execute("INSERT INTO portal_users VALUES(7,1)")
        os.environ['ERP_AI_READER'] = 'machine'

    def new_session(self, name, uid):
        self.db.execute('INSERT INTO erp_sessions VALUES(?,?,?,?)',
                        (server.fingerprint(name), uid, name + '-csrf', int(time.time()) + 500))
        self.sessions[name] = {'HTTP_HOST': 'erp.example.org', 'HTTP_COOKIE': 'erp_sid=' + name}

    def manage(self, action=None, actor='alice', **data):
        env = dict(self.sessions[actor])
        with self.db:
            self.db.execute('BEGIN IMMEDIATE' if action else 'BEGIN')
            who = server.session(self.db, env)
            if action:
                data.update(action=action, _actor=who['name'])
            return link.manage(self.db, who, 'POST' if action else 'GET', data, env)

    def phone(self, path, query, cookie='', **options):
        return link.endpoint(dict(dict(REQUEST_METHOD='GET', HTTP_HOST='erp.example.org', PATH_INFO=path,
                                       QUERY_STRING=query, HTTP_COOKIE=cookie), **options))

    def start(self, actor='alice'):
        started = self.manage('start', actor)
        self.assertEqual(started['stage'], 'waiting')
        self.assertEqual(started['expires_in'], 300)
        self.assertTrue(started['url'].startswith(ORIGIN + link.START + '?ticket='))
        self.scan = urlsplit(started['url']).query
        self.assertFalse(self.manage(actor=actor)['url'])
        status, _, _, headers = self.phone(link.START, self.scan)
        self.assertEqual(status, 303)
        self.assertEqual(self.manage(actor=actor)['stage'], 'scanning')
        params = parse_qs(urlsplit(dict(headers)['Location']).query)
        self.assertEqual(params['client_id'], [APP])
        self.assertEqual(params['redirect_uri'], [ORIGIN + link.CALLBACK])
        self.assertEqual(params['code_challenge_method'], ['S256'])
        self.assertNotIn('scope', params)
        self.assertNotIn('tenant_access_token', params)
        cookie = dict(headers)['Set-Cookie']
        self.assertIn('Secure; HttpOnly; SameSite=Lax', cookie)
        self.cookie = cookie.split(';')[0]
        self.verifier = self.cookie.split('=')[1]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).decode().rstrip('=')
        self.assertEqual(params['code_challenge'], [challenge])
        self.query = 'code=private-code&state=' + params['state'][0]

    def scan_ok(self, actor='alice'):
        self.start(actor)
        token, identity = Mock(status=200), Mock(status=200)
        token.read.return_value = b'{"access_token":"fake-token"}'
        identity.read.return_value = json.dumps(dict(code=0, data=IDENTITY)).encode()
        self.tls.return_value.getresponse.side_effect = [token, identity]
        status, page, media, headers = self.phone(link.CALLBACK, self.query, self.cookie)
        self.assertEqual((status, media), (200, 'text/html'))
        self.assertNotIn('erp_sid', str(headers))
        self.assertNotIn('ou_example', page.decode())
        code = re.search(r'>([0-9]{6})</strong>', page.decode())[1]
        pending = self.manage(actor=actor)
        self.assertEqual(pending['stage'], 'confirm')
        self.assertEqual(pending['name'], '员***')
        self.assertNotIn('match_code', pending)
        self.assertNotIn('open_id', pending)
        return dict(confirmation=pending['confirmation'], match_code=code)

    def bind(self):
        value = self.manage('confirm', **self.scan_ok())
        self.assertEqual(value['stage'], 'bound')
        self.assertTrue(value['bound'])
        return link.target(self.db, server.session(self.db, self.sessions['alice']))

    def test_pairing_uses_provider_and_does_not_create_a_session_or_store_tokens(self):
        target = self.bind()
        self.assertEqual(target['open_id'], IDENTITY['open_id'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM erp_sessions').fetchone()[0], 6)
        self.assertEqual(self.db.execute('SELECT count(*) FROM employee_feishu_scans').fetchone()[0], 0)
        rows = str([tuple(r) for r in self.db.execute('SELECT * FROM employee_feishu_links')])
        for secret in ['private-code', 'fake-token', self.verifier, 'only-a-fixture', '员工某某']:
            self.assertNotIn(secret, rows)
        self.assertEqual([call.args[0] for call in self.tls.call_args_list], ['accounts.feishu.cn', 'open.feishu.cn'])
        exchange, info = self.tls.return_value.request.call_args_list
        self.assertEqual(exchange.args, ('POST', '/oauth/v3/token'))
        body = parse_qs(exchange.kwargs['body'].decode())
        self.assertEqual(body['code_verifier'], [self.verifier])
        self.assertEqual(body['redirect_uri'], [ORIGIN + link.CALLBACK])
        self.assertEqual(info.kwargs['headers']['Authorization'], 'Bearer fake-token')
        self.assertEqual(self.phone(link.CALLBACK, self.query, self.cookie)[0], 403)
        self.assertEqual(self.tls.call_count, 2)
        self.assertFalse(self.manage('unbind')['bound'])
        self.assertNotEqual(self.bind()['binding_id'], target['binding_id'])

    def test_stolen_or_expired_or_reused_ticket_and_wrong_browser(self):
        self.start()
        self.assertEqual(self.phone(link.START, self.scan)[0], 403)
        self.assertEqual(self.phone(link.CALLBACK, self.query, self.cookie, HTTP_HOST='invalid.example.org')[0], 403)
        self.assertEqual(self.phone(link.CALLBACK, self.query + '&code=copy', self.cookie)[0], 400)
        self.assertEqual(self.phone(link.CALLBACK, self.query, link.COOKIE + '=' + 'z'*43)[0], 403)
        self.assertEqual(self.phone(link.CALLBACK, self.query)[0], 403)
        self.assertEqual(self.phone(link.CALLBACK, self.query + '&error=denied', self.cookie)[0], 403)
        self.assertEqual(self.manage()['stage'], 'failed')
        self.start()
        with self.db:
            self.db.execute('UPDATE employee_feishu_scans SET expires=1')
        self.assertEqual(self.phone(link.CALLBACK, self.query, self.cookie)[0], 403)
        self.assertEqual(self.manage()['stage'], 'idle')
        self.tls.assert_not_called()

    def test_only_original_erp_session_can_confirm_and_only_once(self):
        data = self.scan_ok()
        with self.db:
            self.new_session('another', 2)
        for actor in ('bob', 'another'):
            self.assertEqual(self.manage(actor=actor)['stage'], 'idle')
            with self.assertRaises(server.ResponseError):
                self.manage('confirm', actor=actor, **data)
        with self.assertRaises(server.ResponseError):
            self.manage('confirm', **data, open_id='ou_different')
        self.assertTrue(self.manage('confirm', **data)['bound'])
        with self.assertRaises(server.ResponseError):
            self.manage('confirm', **data)
        self.assertFalse(self.manage('confirm', 'bob', **self.scan_ok('bob'))['bound'])
        self.assertEqual(link.resolve(self.db, APP, TENANT, 'ou_example')['name'], 'alice')

    def test_wrong_code_used_ticket_cancellation_and_logout(self):
        data = self.scan_ok()
        wrong = '000001' if data['match_code'] != '000001' else '000002'
        self.assertEqual(self.manage('confirm', **dict(data, match_code=wrong))['stage'], 'failed')
        with self.assertRaises(server.ResponseError):
            self.manage('confirm', **data)
        self.start()
        self.assertEqual(self.manage('cancel')['stage'], 'idle')
        self.assertEqual(self.phone(link.CALLBACK, self.query, self.cookie)[0], 403)
        self.start()
        with self.db:
            self.db.execute('DELETE FROM erp_sessions WHERE user_id=2')
        self.assertEqual(self.phone(link.CALLBACK, self.query, self.cookie)[0], 403)

    def test_roles_are_reloaded_and_restrictions_and_revocations_apply(self):
        for actor in ('preview', 'machine', 'scoped', 'buyer'):
            self.assertFalse(self.manage(actor=actor)['eligible'])
            with self.assertRaises(server.ResponseError):
                self.manage('start', actor)
        self.bind()
        who = server.session(self.db, self.sessions['alice'])
        with self.db:
            self.db.execute("INSERT INTO erp_job_roles VALUES(2,'finance')")
        self.assertEqual(link.resolve(self.db, APP, TENANT, 'ou_example')['role'], 'finance')
        with self.assertRaises(server.ResponseError):
            link.target(self.db, who)
        who = server.session(self.db, self.sessions['alice'])
        with self.assertRaises(server.ResponseError):
            link.target(self.db, dict(dict(who), name='bob'))
        for args in [(APP, TENANT, 'ou_example', 'group'), ('cli_other', TENANT, 'ou_example'),
                     (APP, 'tenant2', 'ou_example'), (APP, TENANT, 'oc_group')]:
            with self.assertRaises(server.ResponseError):
                link.resolve(self.db, *args)
        with self.db:
            self.db.execute('INSERT INTO staff_ad_scopes VALUES(2,1,1)')
        with self.assertRaises(server.ResponseError):
            link.target(self.db, who)
        with self.db:
            self.db.execute('DELETE FROM staff_ad_scopes WHERE user_id=2')
            self.db.execute('INSERT INTO erp_disabled_users VALUES(2)')
            self.db.execute('DELETE FROM erp_disabled_users WHERE user_id=2')
        with self.assertRaises(server.ResponseError):
            link.target(self.db, who)
        self.bind()
        with self.db:
            self.db.execute("UPDATE erp_users SET password_hash='different' WHERE id=2")
        with self.assertRaises(server.ResponseError):
            link.resolve(self.db, APP, TENANT, 'ou_example')

    def test_personal_accounts_only(self):
        for key, value in [('ERP_MCP_USER', 'alice'), ('ERP_AI_READER', 'alice'),
                           ('ERP_FEISHU_ERP_USER', 'alice'), ('ERP_MCP_USERS', '{"alice":"bot"}'),
                           ('ERP_MCP_USERS', 'invalid')]:
            with patch.dict(os.environ, {key: value}):
                self.assertFalse(self.manage()['eligible'])
                with self.assertRaises(server.ResponseError):
                    self.manage('start')
        with self.db:
            self.db.execute("UPDATE erp_users SET name='agent-ads' WHERE id=2")
        self.assertFalse(self.manage()['eligible'])

    def test_config_changes_fail_closed_and_allow_unbinding(self):
        self.bind()
        for key, value in [('ERP_DEMO', '1'), ('ERP_SECURE_COOKIE', '0'), ('ERP_EMPLOYEE_FEISHU_APP_ID', ''),
                           ('ERP_EMPLOYEE_FEISHU_ORIGIN', 'http://example.org'),
                           ('ERP_EMPLOYEE_FEISHU_TENANT_KEY', 'tenant2')]:
            with patch.dict(os.environ, {key: value}), self.assertRaises(server.ResponseError):
                link.target(self.db, server.session(self.db, self.sessions['alice']))
        with patch.dict(os.environ, {'ERP_EMPLOYEE_FEISHU_APP_SECRET': ''}):
            self.assertFalse(self.manage()['enabled'])
            self.assertFalse(self.manage('unbind')['bound'])

    def test_remote_errors_redacted_and_wrong_identity_rejected(self):
        self.start()
        self.tls.return_value.getresponse.side_effect = TimeoutError('private-credential')
        status, body, *_ = self.phone(link.CALLBACK, self.query, self.cookie)
        self.assertEqual(status, 502)
        self.assertNotIn(b'private-credential', body)
        self.assertEqual(self.manage()['stage'], 'failed')
        for bad in (dict(IDENTITY, tenant_key='tenant2'), dict(IDENTITY, open_id='oc_group')):
            self.start()
            with patch.object(link, '_identity', return_value=bad):
                self.assertEqual(self.phone(link.CALLBACK, self.query, self.cookie)[0], 403)
                self.assertEqual(self.manage()['stage'], 'failed')

    def test_no_db_lock_during_socket_exchange_and_cancel_wins(self):
        mock = Mock()
        with patch.dict(os.environ, {'ERP_EMPLOYEE_FEISHU_SOCKET': '/fake', 'ERP_EMPLOYEE_FEISHU_APP_SECRET': ''}), \
                patch.dict(sys.modules, employee_delivery=mock):
            self.start()
            def exchange(code, verifier):
                self.manage('cancel')
                return IDENTITY
            mock.exchange.side_effect = exchange
            self.assertEqual(self.phone(link.CALLBACK, self.query, self.cookie)[0], 403)
            mock.exchange.assert_called_once_with('private-code', self.verifier)
            self.tls.assert_not_called()
            self.assertEqual(self.manage()['stage'], 'idle')

    def test_single_use_even_with_concurrent_callback(self):
        self.start()
        ready = Barrier(2)
        def complete():
            ready.wait(timeout=5)
            return self.phone(link.CALLBACK, self.query, self.cookie)[0]
        with patch.object(link, '_identity', return_value=IDENTITY) as identity, ThreadPoolExecutor(2) as pool:
            statuses = sorted(f.result(timeout=8) for f in [pool.submit(complete), pool.submit(complete)])
            self.assertEqual(statuses, [200, 403])
            identity.assert_called_once()


    def test_web_session_csrf_and_private_callback(self):
        def request(path=link.API, *, query='', cookie='erp_sid=alice', csrf='alice-csrf', data=None):
            raw = json.dumps(data).encode() if data else b''
            env = dict(PATH_INFO=path, HTTP_HOST='erp.example.org', QUERY_STRING=query, HTTP_COOKIE=cookie,
                       HTTP_X_CSRF_TOKEN=csrf, HTTP_ORIGIN=ORIGIN, REQUEST_METHOD='POST' if data else 'GET',
                       CONTENT_TYPE='application/json', CONTENT_LENGTH=str(len(raw)))
            env['wsgi.input'] = io.BytesIO(raw)
            start = Mock()
            output = b''.join(server.application(env, start))
            status, headers = start.call_args.args
            self.assertEqual(dict(headers)['Cache-Control'], 'no-store')
            if path in link.PATHS:
                self.assertEqual(dict(headers)['Referrer-Policy'], 'no-referrer')
            return int(status[:3]), dict(headers), json.loads(output) if path == link.API else output

        self.assertEqual(request(cookie='')[0], 401)
        self.assertEqual(request(csrf='bob-csrf')[0], 403)
        self.assertEqual(request(csrf='', data={'action': 'start'})[0], 403)
        self.assertEqual(request(data={'action': 'start', 'user_id': 3})[0], 400)
        status, _, qr = request(data={'action': 'start'})
        self.assertEqual(status, 200)
        ticket = urlsplit(qr['url']).query
        status, headers, _ = request(link.START, query=ticket, cookie='')
        self.assertEqual(status, 303)
        state = parse_qs(urlsplit(headers['Location']).query)['state'][0]
        with patch.object(link, '_identity', return_value=IDENTITY):
            status, _, html = request(link.CALLBACK, query='state=' + state + '&code=fake-code',
                                      cookie=headers['Set-Cookie'].split(';')[0])
        self.assertEqual(status, 200)
        code = re.search(r'>([0-9]{6})</strong>', html.decode())[1]
        pending = request()[2]
        self.assertEqual(pending['stage'], 'confirm')
        status, _, bound = request(data={'action': 'confirm', 'confirmation': pending['confirmation'],
                                          'match_code': code})
        self.assertEqual(status, 200)
        self.assertTrue(bound['bound'])
        self.assertFalse(bound['can_send'])
        self.assertFalse(request(data={'action': 'unbind'})[2]['bound'])
        audit = str([r[0] for r in self.db.execute('SELECT details FROM erp_trace')])
        for needle in (ticket, state, 'fake-code', 'match_code', pending['confirmation'], 'ou_example', '员***'):
            self.assertNotIn(needle, audit)
