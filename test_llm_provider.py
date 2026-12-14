"""Offline contract checks. Never send a request to a live provider."""
import io
import json
import os
import unittest
from unittest.mock import patch

import llm_provider as llm


class Response(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status


class ProviderTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        https = patch('llm_provider.http.client.HTTPSConnection')
        self.https = https.start()
        self.addCleanup(https.stop)
        self.conn = self.https.return_value
        self.messages = [{'role': 'user', 'content': '核对本月数据'}]
        self.key = 'mock-secret-token'
        os.environ.update(
            ERP_OPENAI_API_KEY='env-should-be-ignored',
            ERP_OPENAI_MODEL='env-model-ignored',
            ERP_DEEPSEEK_API_KEY='env-should-be-ignored-2',
        )

    def test_listing_and_missing_credentials(self):
        choices = llm.models()
        self.assertEqual([row['id'] for row in choices], ['deepseek', 'openai', 'gemini', 'qwen'])
        self.assertFalse(any(row['configured'] for row in choices))
        self.assertTrue(all(row.get('default_model') for row in choices))
        self.assertNotIn('env-should-be-ignored', repr(choices))
        for invalid in ('unknown', 'https://localhost', None, {}):
            with self.assertRaises(llm.ProviderError):
                llm.complete(invalid, 'gpt-5-mini', self.key, self.messages)
        for bad_key in ('', '   ', 'bad key', 'bad\nkey', None):
            with self.assertRaises(llm.ProviderError):
                llm.complete('openai', 'gpt-5-mini', bad_key, self.messages)
        for bad_model in ('', self.key, 'prefix-' + self.key, 'sk-1234', 'AIza1234'):
            with self.assertRaises(llm.ProviderError):
                llm.complete('openai', bad_model, self.key, self.messages)
        self.https.assert_not_called()

    def test_endpoints_and_payloads(self):
        for key, host, prefix in [
            ('openai', 'api.openai.com', '/v1'),
            ('gemini', 'generativelanguage.googleapis.com', '/v1beta/openai'),
            ('deepseek', 'api.deepseek.com', ''),
            ('qwen', 'dashscope.aliyuncs.com', '/compatible-mode/v1'),
        ]:
            with self.subTest(provider=key):
                model_id = key + '-1'
                fake_key = self.key + key
                self.conn.getresponse.return_value = Response(b'{"choices":[{"message":{"content":" ok "}}]}')
                self.assertEqual(llm.complete(key, model_id, fake_key, self.messages), 'ok')
                self.https.assert_called_with(host, timeout=25)
                args, kwargs = self.conn.request.call_args
                self.assertEqual(args, ('POST', prefix + '/chat/completions'))
                self.assertEqual(kwargs['headers']['Authorization'], 'Bearer ' + fake_key)
                body = json.loads(kwargs['body'])
                self.assertEqual(body['messages'], self.messages)
                self.assertEqual(body['model'], model_id)
                self.assertFalse(body['stream'])

    def test_no_redirect_retry_or_secret_echo(self):
        for status in (301, 307, 401, 403, 429, 502, 200):
            self.conn.getresponse.return_value = Response(self.key.encode(), status)
            self.conn.request.reset_mock()
            with self.assertRaises(llm.ProviderError) as ctx:
                llm.complete('openai', 'gpt-5-mini', self.key, self.messages)
            self.assertNotIn(self.key, str(ctx.exception))
            self.conn.request.assert_called_once()

    def test_validation_and_timeout(self):
        for bad in ([], [{'role': 'tool', 'content': 'test'}], [{'role': 'user', 'content': []}],
                    [{'role': 'user', 'content': 'hi', 'url': 'test'}],
                    [{'role': 'user', 'content': '包含 ' + self.key}]):
            with self.assertRaises(llm.ProviderError):
                llm.complete('openai', 'gpt-5-mini', self.key, bad)
        self.https.assert_not_called()
        self.conn.request.side_effect = TimeoutError(self.key)
        with self.assertRaisesRegex(llm.ProviderError, '超时'):
            llm.complete('openai', 'gpt-5-mini', self.key, self.messages)
        self.conn.close.assert_called_once()

    def test_incomplete_and_oversized_response(self):
        for raw in (b'x' * (llm._MAX_BYTES + 1),
                    b'{"choices":[{"message":{"content":"partial"},"finish_reason":"length"}]}',
                    b'{"choices":[{"message":{"content":"mock-secret-token"}}]}'):
            self.conn.getresponse.return_value = Response(raw)
            with self.assertRaises(llm.ProviderError):
                llm.complete('openai', 'gpt-5-mini', self.key, self.messages)
