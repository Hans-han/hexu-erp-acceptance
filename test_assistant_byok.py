"""Production BYOK contract tests for /api/assistant. All provider network calls are mocked."""
import io
import json
import os
import secrets
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

import ads
import assistant
import portal
import server
from qa.accept_http import HTTP


class FakeResponse(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status


class AssistantByokTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.admin_pw = secrets.token_urlsafe(24)
        self.user_pw = secrets.token_urlsafe(24)
        self.fake_key = 'byok-test-secret-key-9876'
        env = patch.dict(os.environ, {
            'ERP_DB': self.tmp.name + '/prod.sqlite3',
            'ERP_DEMO': '0',
            'ERP_SECURE_COOKIE': '0',
            'ERP_ADMIN_USER': 'owner',
            'ERP_ADMIN_PASSWORD': self.admin_pw,
            'ERP_ASSISTANT_BYOK': '1',
            'ERP_DEEPSEEK_API_KEY': 'platform-env-key-forbidden',
            'ERP_DEEPSEEK_MODEL': 'deepseek-chat',
        })
        env.start()
        self.addCleanup(env.stop)
        https_patch = patch('llm_provider.http.client.HTTPSConnection')
        self.https = https_patch.start()
        self.addCleanup(https_patch.stop)
        self.https.return_value.getresponse.side_effect = AssertionError('unexpected outbound provider call')
        server.initialize()
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES('ops',?,'editor')",
                       (server.hash_password(self.user_pw),))
            db.execute("INSERT INTO erp_job_roles SELECT id,'operations' FROM erp_users WHERE name='ops'")
            db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES('viewer',?,'viewer')",
                       (server.hash_password(self.user_pw),))
            db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES('scoped_admin',?,'admin')",
                       (server.hash_password(self.user_pw),))
            db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES('cust',?,'viewer')",
                       (server.hash_password(self.user_pw),))
            db.execute("INSERT INTO portal_clients(client) VALUES('客户甲')")
            cid = db.execute("SELECT id FROM portal_clients WHERE client='客户甲'").fetchone()[0]
            portal.bind(db, 'cust', cid, 1)
            ads.account(db, dict(client='客户甲', account_id='AD-100', start_date='2026-12-01', wallet_id='W-100'))
            db.execute("INSERT INTO ad_spend VALUES('AD-100','2026-12-12',12300,10000)")
        with closing(server.connect()) as db, db:
            uid = db.execute("SELECT id FROM erp_users WHERE name='scoped_admin'").fetchone()[0]
            db.execute("INSERT INTO staff_ad_scopes(user_id,restricted,version) VALUES(?,1,1)", (uid,))
        self.http = HTTP('tcp')
        self.addCleanup(self.http.close)

    def login(self, username='owner', password=None):
        return self.http.call('/api/login', dict(username=username, password=password or self.admin_pw))

    def byok_payload(self, **overrides):
        base = {
            'agent': 'ads',
            'model': 'deepseek',
            'model_id': 'deepseek-flash',
            'api_key': self.fake_key,
            'confirm_self_pay': True,
            'messages': [{'role': 'user', 'content': '查询 2026-12-12 的广告消耗'}],
        }
        base.update(overrides)
        return base

    def test_admin_byok_success_and_no_erp_receipt_or_plaintext_audit(self):
        self.login()
        opts = self.http.call('/api/assistant')
        self.assertTrue(opts['byok'])
        self.assertFalse(opts['demo'])
        self.assertNotIn('platform-env-key', json.dumps(opts))
        self.assertEqual([m['id'] for m in opts['models'] if not m['configured']], [])

        payload = self.byok_payload(messages=[
            {'role': 'user', 'content': '昨天的消耗'},
            {'role': 'assistant', 'content': 'ERP_RECEIPT_DO_NOT_SEND_999'},
            {'role': 'user', 'content': '查询 2026-12-12 的广告消耗'},
        ])
        conn = self.https.return_value
        conn.getresponse.side_effect = None
        conn.getresponse.return_value = FakeResponse(
            b'{"choices":[{"message":{"content":"{\\"tool\\":\\"get_ad_report\\",\\"args\\":{\\"date\\":\\"2026-12-12\\",\\"balance_date\\":\\"2026-12-12\\"}}"}}]}'
        )
        res = self.http.call('/api/assistant', payload)
        self.assertEqual(res['model'], 'deepseek')
        self.assertEqual(res['tools'], ['get_ad_report'])
        self.assertIn('123.00', res['answer'])
        self.https.assert_called_once_with('api.deepseek.com', timeout=25)
        _, kwargs = conn.request.call_args
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer ' + self.fake_key)
        sent_body = kwargs['body'].decode('utf-8')
        self.assertNotIn('ERP_RECEIPT_DO_NOT_SEND_999', sent_body)
        self.assertNotIn('123.00', sent_body)

        with closing(server.connect()) as db:
            traces = db.execute("SELECT details, object FROM erp_trace").fetchall()
            blob = json.dumps([dict(r) for r in traces], ensure_ascii=False)
            self.assertNotIn(self.fake_key, blob)
            self.assertNotIn('查询 2026-12-12 的广告消耗', blob)
            self.assertNotIn('deepseek-flash', blob)

    def test_builtin_works_with_or_without_byok(self):
        for flag in ('0', '1'):
            with patch.dict(os.environ, {'ERP_ASSISTANT_BYOK': flag}):
                self.login()
                r = self.http.call('/api/assistant', {
                    'agent': 'ads', 'model': 'builtin',
                    'messages': [{'role': 'user', 'content': '查询 2026-12-12 消耗'}],
                })
                self.assertEqual(r['tools'], ['get_ad_report'])
                self.assertIn('123.00', r['answer'])
        self.https.assert_not_called()

    def test_role_demo_switch_origin_csrf_and_transport_gates(self):
        for user in ('ops', 'viewer'):
            self.login(user, self.user_pw)
            opts = self.http.call('/api/assistant')
            self.assertFalse(opts['byok'])
            self.http.call('/api/assistant', self.byok_payload(), expected=400)

        self.login('scoped_admin', self.user_pw)
        self.http.call('/api/assistant', expected=403)
        self.http.call('/api/assistant', self.byok_payload(), expected=403)

        self.login('cust', self.user_pw)
        self.http.call('/api/assistant', expected=403)
        self.http.call('/api/assistant', self.byok_payload(), expected=403)

        self.login()
        with patch.dict(os.environ, {'ERP_ASSISTANT_BYOK': '0'}):
            opts = self.http.call('/api/assistant')
            self.assertFalse(opts['byok'])
            self.http.call('/api/assistant', self.byok_payload(), expected=400)

        self.http.call('/api/assistant', self.byok_payload(), use_csrf=False, expected=403)

        who = dict(name='owner', role='admin')
        for bad_env in (
            {},
            {'REMOTE_ADDR': '10.0.0.5', 'HTTP_HOST': 'erp.example.com'},
            {'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': '127.0.0.1:8000', 'HTTP_X_FORWARDED_FOR': '1.2.3.4'},
            {'REMOTE_ADDR': '10.0.0.5', 'HTTP_HOST': 'erp.example.com', 'HTTP_X_FORWARDED_PROTO': 'https'},
        ):
            self.assertFalse(assistant.options(who, False, bad_env)['byok'])
            with self.assertRaises(ValueError):
                assistant.plan(self.byok_payload(), who, False, dict(bad_env))

        with patch.dict(os.environ, {'ERP_TRUSTED_PROXY': '127.0.0.1'}):
            proxied = {'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': 'erp.example.com', 'HTTP_X_FORWARDED_PROTO': 'https'}
            self.assertTrue(assistant.options(who, False, proxied)['byok'])

        bad_origin_env = {
            'REQUEST_METHOD': 'POST',
            'PATH_INFO': '/api/assistant',
            'HTTP_HOST': '127.0.0.1:8000',
            'HTTP_ORIGIN': 'https://evil.example',
            'CONTENT_TYPE': 'application/json',
            'CONTENT_LENGTH': '2',
            'wsgi.input': io.BytesIO(b'{}'),
        }
        status_out = []
        server.application(bad_origin_env, lambda s, h: status_out.append(s))
        self.assertTrue(status_out[0].startswith('403'))
        self.https.assert_not_called()

    def test_field_validation_and_no_early_trace_leak(self):
        self.login()
        bad_payloads = [
            self.byok_payload(confirm_self_pay=False),
            self.byok_payload(confirm_self_pay=1),
            self.byok_payload(confirm_self_pay='true'),
            self.byok_payload(api_key=''),
            self.byok_payload(api_key='   '),
            self.byok_payload(api_key='bad key'),
            self.byok_payload(api_key='bad\x00key'),
            self.byok_payload(api_key='k' * 4097),
            self.byok_payload(model_id=''),
            self.byok_payload(model_id=self.fake_key),
            self.byok_payload(model_id='m-' + self.fake_key),
            self.byok_payload(model_id='sk-12345'),
            self.byok_payload(url='https://evil.example'),
            self.byok_payload(messages=[{'role': 'user', 'content': '测试 ' + self.fake_key}]),
            {'agent': 'ads', 'model': 'builtin', 'api_key': self.fake_key, 'messages': [{'role': 'user', 'content': '查询'}]},
        ]
        for bad in bad_payloads:
            self.http.call('/api/assistant', bad, expected=400)
        self.https.assert_not_called()

        with closing(server.connect()) as db:
            blob = json.dumps([dict(r) for r in db.execute("SELECT details, object FROM erp_trace").fetchall()], ensure_ascii=False)
            self.assertNotIn(self.fake_key, blob)
            self.assertNotIn('evil.example', blob)

    def test_provider_failures_unicode_escape_key_and_no_echo(self):
        self.login()
        conn = self.https.return_value
        conn.getresponse.side_effect = None
        for status in (401, 403, 429, 502):
            conn.request.reset_mock()
            conn.getresponse.return_value = FakeResponse(self.fake_key.encode(), status)
            res = self.http.call('/api/assistant', self.byok_payload(), expected=400)
            self.assertNotIn(self.fake_key, res['error'])
            conn.request.assert_called_once()

        # Unicode-escaped secret inside nested tool args must be rejected before ERP read
        escaped_key = ''.join(f'\\u{ord(c):04x}' for c in self.fake_key)
        inner = '{"tool":"get_stock","args":{"sku":"' + escaped_key + '"}}'
        outer = json.dumps({'choices': [{'message': {'content': inner}}]}).encode()
        conn.getresponse.return_value = FakeResponse(outer)
        with patch('workbench_mcp.read_tool', side_effect=AssertionError('must not read ERP')):
            res = self.http.call('/api/assistant', self.byok_payload(agent='distribution'), expected=400)
        self.assertNotIn(self.fake_key, res['error'])

        # Deeply nested JSON & invalid surrogate Unicode must be rejected safely
        deep = 'x'
        for _ in range(25):
            deep = [deep]
        conn.getresponse.return_value = FakeResponse(
            json.dumps({'choices': [{'message': {'content': json.dumps({'tool': 'get_overview', 'args': {'x': deep}})}}]}).encode()
        )
        res = self.http.call('/api/assistant', self.byok_payload(agent='distribution'), expected=400)
        self.assertNotIn(self.fake_key, res['error'])

        conn.getresponse.return_value = FakeResponse(
            json.dumps({'choices': [{'message': {'content': '{"answer":"' + self.fake_key + '"}'}}]}).encode()
        )
        res = self.http.call('/api/assistant', self.byok_payload(), expected=400)
        self.assertNotIn(self.fake_key, res['error'])

    def test_recheck_ad_scoped_after_model_wait(self):
        self.login()
        def restrict_during_wait(*args, **kwargs):
            with closing(server.connect()) as db, db:
                uid = db.execute("SELECT id FROM erp_users WHERE name='owner'").fetchone()[0]
                db.execute("INSERT OR REPLACE INTO staff_ad_scopes(user_id,restricted,version) VALUES(?,1,1)", (uid,))
            return FakeResponse(
                b'{"choices":[{"message":{"content":"{\\"tool\\":\\"get_ad_report\\",\\"args\\":{\\"date\\":\\"2026-12-12\\",\\"balance_date\\":\\"2026-12-12\\"}}"}}]}'
            )

        self.https.return_value.getresponse.side_effect = restrict_during_wait
        res = self.http.call('/api/assistant', self.byok_payload(), expected=403)
        self.assertNotIn('123.00', json.dumps(res))

class ReaderScope(unittest.TestCase):
    def test_opt_in_relay_scope(self):
        env = {"wsgi.url_scheme":"https"}
        who = dict(name="internal",role="viewer")
        with patch.dict(os.environ, ERP_ASSISTANT_BYOK="1", ERP_ASSISTANT_READER="internal",
                        ERP_AGENT_READER="internal", ERP_LLM_SOCKET="/run/hexu-llm.sock"):
            opts = assistant.options(who, False, env)
            self.assertTrue(opts["byok"])
            self.assertEqual([m["id"] for m in opts["models"]],["builtin","deepseek","openai"])
            for actor in (dict(who,name="external"), dict(who,role="customer"),dict(who,ad_scoped=True)):
                self.assertFalse(assistant.byok_allowed(actor, False, env))
            self.assertFalse(assistant.byok_allowed(who, True, env))
            self.assertFalse(assistant.byok_allowed(who, False, {}))
