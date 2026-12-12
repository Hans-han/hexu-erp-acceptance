"""Resource-server authorization contract. No external identity provider required."""
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import mcp_oauth
import server
import workbench_mcp as mcp


class OAuth(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ,{
            "ERP_DB":str(Path(root.name)/"demo.db"), "ERP_DEMO":"1",
            "ERP_MCP_OAUTH_RESOURCE":"https://erp.example/mcp",
            "ERP_MCP_OAUTH_ISSUER":"https://auth.example",
            "ERP_MCP_OAUTH_INTROSPECTION":"https://auth.example/introspect",
            "ERP_MCP_OAUTH_CLIENT_ID":"erp", "ERP_MCP_OAUTH_CLIENT_SECRET":"example",
            "ERP_MCP_OAUTH_USERS":'{"mapped":"demo"}',
            "ERP_MCP_EXTENDED":"1", "ERP_MCP_WRITES":"1", "ERP_MCP_TOKEN":"s"*40})
        env.start()
        self.addCleanup(env.stop)
        server.initialize()
        self.active = {"active":True,"iss":"https://auth.example","aud":["https://erp.example/mcp"],
                       "exp":int(time.time())+300,"scope":"mcp:read","sub":"mapped"}

    def rpc(self, method="tools/list", header="Bearer fixture", **params):
        raw = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)).encode()
        return mcp.endpoint({"REQUEST_METHOD":"POST","CONTENT_LENGTH":str(len(raw)),
            "CONTENT_TYPE":"application/json","wsgi.input":io.BytesIO(raw),"HTTP_AUTHORIZATION":header})

    def test_metadata_and_challenge(self):
        with patch.object(mcp_oauth,"inspect_token") as check:
            code,_,_,headers = self.rpc(header="")
            self.assertEqual(code,401)
            self.assertIn('resource_metadata="https://erp.example/.well-known/oauth-protected-resource/mcp"',
                          dict(headers)["WWW-Authenticate"])
            self.assertEqual(self.rpc(header="Bearer "+"s"*40)[0],401)
            check.assert_not_called()
        cfg = json.loads(mcp.metadata({"REQUEST_METHOD":"GET"})[1])
        self.assertEqual(cfg["authorization_servers"],["https://auth.example"])
        self.assertNotIn("CLIENT_SECRET",cfg)
        with patch.dict(os.environ,{"ERP_MCP_OAUTH_INTROSPECTION":"http://bad.example"}):
            with self.assertRaises(server.ResponseError) as err:
                self.rpc()
            self.assertEqual(err.exception.status,503)
        with patch.dict(os.environ,{"ERP_MCP_OAUTH_"+k:"" for k in mcp_oauth.KEYS}):
            with self.assertRaises(server.ResponseError) as err:
                mcp.metadata({"REQUEST_METHOD":"GET"})
            self.assertEqual(err.exception.status,404)

    def test_claim_boundaries(self):
        with patch.object(mcp_oauth,"inspect_token") as check:
            for changes in ({"active":False},{"active":1},{"aud":["another"]},{"exp":1},
                            {"iss":"https://other.example"},{"sub":"unknown"},{"nbf":int(time.time())+600},
                            {"token_type":"refresh_token"},{"cnf":{}},{"scope":False}):
                check.return_value = dict(self.active, **changes)
                with self.subTest(changes=changes):
                    self.assertEqual(self.rpc()[0],401)
            check.return_value = dict(self.active,scope="mcp:write")
            self.assertEqual(self.rpc()[0],403)
            check.return_value = self.active
            self.assertEqual(len(json.loads(self.rpc()[1])["result"]["tools"]),4)
            self.assertEqual(self.rpc("tools/call",name="claim_order")[0],403)
            self.assertEqual(self.rpc("tools/call",name="get_overview")[0],403)
            check.return_value = dict(self.active,scope="mcp:read mcp:extended mcp:write")
            self.assertEqual(len(json.loads(self.rpc()[1])["result"]["tools"]),len(mcp.CATALOG))
            with patch.dict(os.environ,{"ERP_MCP_WRITES":"0"}):
                self.assertEqual(len(json.loads(self.rpc()[1])["result"]["tools"]),len(mcp.CATALOG)-2)

    def test_introspection_post_and_rejected_redirect(self):
        with patch.object(mcp_oauth.http.client,"HTTPSConnection") as create:
            connection = create.return_value
            reply = connection.getresponse.return_value
            reply.status = 200
            reply.headers.get_content_type.return_value = "application/json"
            reply.read.return_value = json.dumps(self.active).encode()
            self.assertEqual(self.rpc()[0],200)
            self.assertEqual(connection.request.call_args.args,("POST","/introspect"))
            self.assertIn("token=fixture",connection.request.call_args.kwargs["body"])
            reply.status = 307
            with self.assertRaises(server.ResponseError) as err:
                self.rpc()
            self.assertEqual(err.exception.status,503)
            self.assertEqual(create.call_count,2)
