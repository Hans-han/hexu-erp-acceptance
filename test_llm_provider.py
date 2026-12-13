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
        self.messages = [{'role':'user', 'content':'核对本月数据'}]
        self.key = 'mock-secret-token'
        os.environ.update(ERP_OPENAI_API_KEY=self.key, ERP_OPENAI_MODEL='sample-1')

    def test_listing_and_missing_credentials(self):
        choices = llm.models()
        self.assertEqual([row['id'] for row in choices if row['configured']], ['openai'])
        self.assertNotIn(self.key, repr(choices))
        for invalid in ('qwen', 'https://localhost', None, {}):
            with self.assertRaises(llm.ProviderError):
                llm.complete(invalid, self.messages)
        os.environ['ERP_OPENAI_MODEL'] = self.key
        self.assertFalse(llm.models()[0]['configured'])
        self.https.assert_not_called()

    def test_endpoints_and_payloads(self):
        for key, host, prefix in [
            ('openai','api.openai.com','/v1'),
            ('gemini','generativelanguage.googleapis.com','/v1beta/openai'),
            ('deepseek','api.deepseek.com',''),
            ('qwen','dashscope.aliyuncs.com','/compatible-mode/v1'),
        ]:
            with self.subTest(provider=key):
                env = 'ERP_' + key.upper()
                os.environ[env+'_MODEL'] = key+'-1'
                os.environ[env+'_API_KEY'] = self.key+key
                self.conn.getresponse.return_value = Response(b'{"choices":[{"message":{"content":" ok "}}]}')
                self.assertEqual(llm.complete(key, self.messages), 'ok')
                self.https.assert_called_with(host, timeout=25)
                args, kwargs = self.conn.request.call_args
                self.assertEqual(args, ('POST', prefix+'/chat/completions'))
                self.assertEqual(kwargs['headers']['Authorization'], 'Bearer '+self.key+key)
                body = json.loads(kwargs['body'])
                self.assertEqual(body['messages'], self.messages)
                self.assertEqual(body['model'], key+'-1')
                self.assertFalse(body['stream'])

    def test_no_redirect_retry_or_secret_echo(self):
        for status in (301, 307, 401, 403, 429, 502, 200):
            self.conn.getresponse.return_value = Response(self.key.encode(), status)
            self.conn.request.reset_mock()
            with self.assertRaises(llm.ProviderError) as ctx:
                llm.complete('openai', self.messages)
            self.assertNotIn(self.key, str(ctx.exception))
            self.conn.request.assert_called_once()

    def test_validation_and_timeout(self):
        for bad in ([], [{'role':'tool','content':'test'}], [{'role':'user','content':[]}],
                    [{'role':'user','content':'hi','url':'test'}]):
            with self.assertRaises(llm.ProviderError):
                llm.complete('openai', bad)
        self.https.assert_not_called()
        self.conn.request.side_effect = TimeoutError(self.key)
        with self.assertRaisesRegex(llm.ProviderError, '超时'):
            llm.complete('openai', self.messages)
        self.conn.close.assert_called_once()

    def test_incomplete_and_oversized_response(self):
        for raw in (b'x'*(llm._MAX_BYTES+1),
                    b'{"choices":[{"message":{"content":"partial"},"finish_reason":"length"}]}',
                    b'{"choices":[{"message":{"content":"mock-secret-token"}}]}'):
            self.conn.getresponse.return_value = Response(raw)
            with self.assertRaises(llm.ProviderError):
                llm.complete('openai', self.messages)
