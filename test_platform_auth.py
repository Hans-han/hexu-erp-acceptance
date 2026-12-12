import io
import json
import unittest
from unittest.mock import patch

import platform_auth as auth

URL = 'https://open.oceanengine.com/mcp'
SECRET = json.dumps({'mcpServers':{'ocean':{'url':URL,'headers':{'Authorization':'Bearer mock-private'}}}})


class Response(io.BytesIO):
    def __init__(self, body, status=200, **headers):
        super().__init__(body)
        self.status, self.headers = status, headers

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


class MCPTests(unittest.TestCase):
    def test_discovery_only(self):
        init = json.dumps(dict(jsonrpc='2.0', id=1, result=dict(protocolVersion=auth.VERSIONS[0],
                          capabilities={'tools':{}}))).encode()
        event = b'data: {"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"ignored"}]}}\n\n'
        with patch('platform_auth.http.client.HTTPSConnection') as conn:
            c = conn.return_value
            c.getresponse.side_effect = [Response(init, **{'Mcp-Session-Id':'fake'}),
                Response(b'', 202), Response(event, **{'Content-Type':'text/event-stream'})]
            self.assertEqual(auth.discover(SECRET), {'tools':1})
            self.assertEqual([json.loads(x.args[2])['method'] for x in c.request.call_args_list],
                             ['initialize','notifications/initialized','tools/list'])
            self.assertEqual(c.request.call_args.args[3]['Mcp-Session-Id'],'fake')

    def test_no_redirect_or_leak(self):
        for status in (302,401,403,500):
            with patch('platform_auth.http.client.HTTPSConnection') as conn:
                conn.return_value.getresponse.return_value = Response(b'mock-private',status)
                with self.assertRaises(auth.CenterError) as e:
                    auth.discover(SECRET)
                self.assertNotIn('mock-private',str(e.exception))
                self.assertEqual(conn.call_count,1)

    def test_strict_origin(self):
        for bad in ['http://open.oceanengine.com/mcp','https://open.oceanengine.com.evil.test/mcp',
                    'https://open.oceanengine.com@localhost/mcp','https://127.0.0.1/mcp']:
            with self.assertRaises(ValueError):
                auth.mcp_config(SECRET.replace(URL,bad))
        with self.assertRaises(ValueError):
            auth.mcp_config(SECRET.replace('Authorization','Host'))
