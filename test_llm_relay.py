"""Offline checks for the local stream, worker isolation and BYOK boundary."""
from concurrent.futures import ThreadPoolExecutor
from configparser import ConfigParser
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import llm_provider as llm
import llm_relay
from test_llm_provider import Response

ROOT = Path(__file__).resolve().parent
KEY = 'test-only-credential-765'
REQUEST = dict(provider='deepseek', model_id='model-test', api_key=KEY,
               messages=[dict(role='user', content='测试连接')])
# The isolated process has no ERP imports, database or external connector.
WORKER = """
import http.client, io, json, socket, sys
from unittest.mock import patch
from llm_relay import main
def offline(*a, **kw):
    raise AssertionError
socket.create_connection = offline
response = io.BytesIO(json.dumps({'choices':[{'message':{'content':'响应正常'}}]}).encode())
response.status = 200
with patch.object(http.client, 'HTTPSConnection') as https:
    conn = https.return_value
    conn.getresponse.return_value = response
    assert main() == 0
    https.assert_called_once_with(sys.argv[1], timeout=25)
    conn.request.assert_called_once()
    args, kwargs = conn.request.call_args
    assert args == ('POST', sys.argv[2])
    assert kwargs['headers']['Authorization'] == 'Bearer test-only-credential-765'
    assert b'test-only-credential-765' not in kwargs['body']
    assert json.loads(kwargs['body'])['messages'][0]['content'] == '测试连接'
    assert not {'server', 'sqlite3', 'assistant'} & sys.modules.keys()
"""


class RelayTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        self.addCleanup(env.stop)
        env.start()
        https = patch('llm_provider.http.client.HTTPSConnection')
        self.addCleanup(https.stop)
        self.https = https.start()

    def exchange(self, handler, provider='deepseek'):
        with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX) as listener:
            path = os.path.join(directory, 'relay.sock')
            listener.bind(path)
            listener.settimeout(5)
            listener.listen(1)
            os.environ['ERP_LLM_SOCKET'] = path
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(llm.complete, **dict(REQUEST, provider=provider))
                peer, _ = listener.accept()
                with peer:
                    handler(peer)
                return future.result(timeout=5)

    def test_accepted_unix_stream_and_isolated_worker(self):
        for provider, host, path in [('deepseek', 'api.deepseek.com', '/chat/completions'),
                                     ('openai', 'api.openai.com', '/v1/chat/completions')]:
            with self.subTest(provider=provider):
                def serve(peer):
                    child = subprocess.run([sys.executable, '-B', '-c', WORKER, host, path],
                                           cwd=ROOT, env={'PYTHONUTF8': '1'}, timeout=8,
                                           stdin=peer, stdout=peer, stderr=subprocess.PIPE)
                    self.assertEqual(child.stderr, b'')
                    self.assertEqual(child.returncode, 0)
                self.assertEqual(self.exchange(serve, provider), '响应正常')
        self.https.assert_not_called()

    def test_client_enforces_allowlist_before_connecting(self):
        os.environ['ERP_LLM_SOCKET'] = '/run/hexu-llm.sock'
        self.assertEqual([m['id'] for m in llm.models()], ['deepseek', 'openai'])
        with patch.object(socket, 'socket') as connect:
            for bad in [dict(provider='qwen'), dict(provider='gemini'), dict(provider='https://example.invalid'),
                        dict(model_id='https://example.invalid'), dict(api_key='bad\nkey'),
                        dict(messages=[dict(role='user', content=KEY)]),
                        dict(messages=[dict(role='user', content='x' * llm._RELAY_BYTES)])]:
                with self.assertRaises(llm.ProviderError):
                    llm.complete(**dict(REQUEST, **bad))
            connect.assert_not_called()
        self.https.assert_not_called()

    def test_worker_rechecks_fields_independently(self):
        mistakes = [dict(provider='gemini'), dict(provider='qwen'), dict(provider=[]),
                    dict(model_id='https://example.invalid'), dict(url='https://example.invalid'),
                    dict(api_key='bad\nkey'), dict(messages=[dict(role='user', content=KEY)]),
                    dict(messages=[dict(role='user', content='x' * llm._MAX_BYTES)])]
        requests = [json.dumps(dict(REQUEST, **bad)).encode() for bad in mistakes]
        requests.extend([b'', b'null', b'{}{}', b'\xff', b'a' * (llm._RELAY_BYTES + 1)])
        for raw in requests:
            result = llm_relay._dispatch(raw)
            self.assertIn('error', result)
            self.assertNotIn(KEY, repr(result))
        os.environ['ERP_LLM_SOCKET'] = '/run/hexu-llm.sock'
        with patch.object(socket, 'socket') as connect:
            self.assertIn('error', llm_relay._dispatch(json.dumps(REQUEST).encode()))
            connect.assert_not_called()
        self.https.assert_not_called()

    def test_worker_does_not_leak_provider_errors_or_retry(self):
        conn = self.https.return_value
        raw = json.dumps(REQUEST).encode()
        for status, code in [(401, 'auth'), (429, 'quota'), (307, 'provider'), (500, 'provider')]:
            conn.request.reset_mock()
            conn.getresponse.return_value = Response(KEY.encode(), status)
            self.assertEqual(llm_relay._dispatch(raw), {'error':code})
            conn.request.assert_called_once()
        conn.request.side_effect = TimeoutError(KEY)
        self.assertEqual(llm_relay._dispatch(raw), {'error':'timeout'})
        child = subprocess.run([sys.executable, '-B', '-c',
            'import llm_relay as r; from unittest.mock import patch\n'
            'with patch.object(r.llm, "complete", side_effect=RuntimeError("private-error")): r.main()'],
            cwd=ROOT, env={'PYTHONUTF8':'1'}, input=raw, capture_output=True, timeout=8)
        self.assertEqual(child.stderr, b'')
        self.assertEqual(json.loads(child.stdout), {'error':'unavailable'})

    def test_malformed_or_disconnected_relay_never_falls_back(self):
        for payload in (b'', b'{', b'{"answer":""}', b'{"error":[]}', b'{"error":"auth"}',
                        json.dumps({'error':KEY}).encode(), json.dumps({'answer':KEY}).encode(),
                        b'x' * (llm._RELAY_BYTES + 1)):
            def reply(peer):
                with peer.makefile('rb') as stream:
                    self.assertEqual(json.load(stream), REQUEST)
                peer.sendall(payload)
            with self.assertRaises(llm.ProviderError) as raised:
                self.exchange(reply)
            self.assertNotIn(KEY, str(raised.exception))
        for path in ('', 'https://example.invalid', '/nonexistent/hexu-llm.sock'):
            os.environ['ERP_LLM_SOCKET'] = path
            with self.assertRaisesRegex(llm.ProviderError, '转发服务'):
                llm.complete(**REQUEST)
        with patch.object(socket, 'socket') as unix:
            stub = unix.return_value.__enter__.return_value
            stub.connect.side_effect = TimeoutError(KEY)
            with self.assertRaisesRegex(llm.ProviderError, '超时'):
                llm.complete(**REQUEST)
            stub.connect.assert_called_once()
        self.https.assert_not_called()

    def test_socket_activation_and_isolation(self):
        units = ConfigParser(interpolation=None)
        units.read([ROOT/'ops'/'hexu-llm.socket', ROOT/'ops'/'hexu-llm.service'])
        sock, service = units['Socket'], units['Service']
        self.assertEqual((sock['ListenStream'], sock['SocketUser'], sock['SocketMode'], sock['Accept']),
                         ('/run/hexu-llm.sock', 'hexu-preview', '0600', 'yes'))
        self.assertTrue(0 < sock.getint('MaxConnections') <= 8)
        self.assertEqual((service['StandardInput'], service['StandardOutput'], service['StandardError']),
                         ('socket', 'socket', 'null'))
        self.assertEqual(service['ExecStart'], '/usr/bin/python3 -B -m llm_relay')
        for key in ('DynamicUser', 'NoNewPrivileges', 'ProtectHome', 'PrivateTmp'):
            self.assertTrue(service.getboolean(key))
        self.assertEqual(service['LimitCORE'], '0')
        self.assertEqual(service['Restart'], 'no')
        self.assertEqual(service['ProtectSystem'], 'strict')
        self.assertNotIn('EnvironmentFile', service)
        self.assertIn('RuntimeMaxSec', service)
