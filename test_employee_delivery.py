"""No bot credentials, business data or network access. Exercise actual WSGI routing."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

import employee_bridge as bridge
import employee_delivery as delivery
import employee_feishu as identity
from qa.accept_http import HTTP
import server
import jackyun_report
from test_inventory_catalog import seed

APP = 'cli_synthetic'
TENANT = 'company-test'
PERSON = 'ou_employee1'
QUERY = dict(agent='distribution',query=dict(tool='get_stock', args=dict(sku='00000000')))
IDENTITY = dict(profile=bridge.PROFILE,appId=APP,brand='feishu',identity='bot',available=True)
RESPONSE = dict(ok=True,identity='bot',data=dict(message_id='om_botresult'))


class EmployeeDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.password = secrets.token_urlsafe(24)
        file = Path(tmp.name)/'stock'
        jackyun_report.publish(file, seed(4))
        settings = dict(ERP_DB=tmp.name+'/test.sqlite',ERP_ADMIN_USER='staff',ERP_ADMIN_PASSWORD=self.password,
            ERP_COMPACT_ONLY='1',ERP_SECURE_COOKIE='1',ERP_JKY_INVENTORY_FILE=str(file),
            ERP_EMPLOYEE_FEISHU_SEND='1',ERP_EMPLOYEE_FEISHU_SOCKET='/unused',
            ERP_EMPLOYEE_FEISHU_ORIGIN='https://127.0.0.1',ERP_EMPLOYEE_FEISHU_TENANT_KEY=TENANT,
            ERP_EMPLOYEE_FEISHU_APP_ID=APP)
        env = patch.dict(os.environ,settings,clear=True)
        env.start()
        self.addCleanup(env.stop)
        with patch.object(server,'HASH_ROUNDS',500):
            server.initialize()
            self.db=server.connect()
            self.addCleanup(self.db.close)
            with self.db:
                self.db.execute("INSERT INTO erp_users VALUES(2,'second',?,'viewer')",(server.hash_password(self.password),))
                for uid, target in [(1,PERSON),(2,'ou_employee2')]:
                    self.db.execute('INSERT INTO employee_feishu_links VALUES(?,?,?,?,?,?,?)',
                        (uid,APP,TENANT,target,'员*',secrets.token_urlsafe(32),int(time.time())-8))
        rpc = patch.object(delivery,'_rpc',side_effect=lambda _,obj: bridge.dispatch(obj))
        self.rpc=rpc.start()
        self.addCleanup(rpc.stop)
        cli = patch.object(bridge,'_cli',side_effect=[IDENTITY,RESPONSE])
        self.cli=cli.start()
        self.addCleanup(cli.stop)
        self.client=self.login('staff')
        self.original=self.client.call('/api/assistant',QUERY)
        self.payload=dict(QUERY,receipt=self.original['receipt'],confirm=True,request_id=str(uuid.uuid4()))
        self.event=dict(type=bridge.EVENT,chat_type='p2p',message_type='text',sender_type='user',
                        sender_id=PERSON,content='库存 00000000',message_id='om_question',
                        create_time=str(int(time.time()*1000)))

    def login(self,user):
        http=HTTP('pair')
        self.addCleanup(http.close)
        http.call('/api/login',dict(username=user,password=self.password))
        return http

    def test_to_self_and_retry(self):
        state=self.client.call(identity.API)
        self.assertTrue(state['bound'] and state['can_send'])
        self.assertNotIn(PERSON,json.dumps(state))
        self.assertEqual(self.client.call(delivery.SEND,self.payload)['status'],'accepted')
        args,body=self.cli.call_args.args
        self.assertIn('--user-id',args)
        self.assertNotIn('--chat-id',args)
        self.assertIn(PERSON,args)
        card=json.loads(body)
        table=next(c for c in card['body']['elements'] if c['tag']=='table')
        self.assertEqual(len(table['rows']),1)
        self.assertFalse(card['config']['enable_forward'])
        self.assertNotIn('api_key',body)
        self.assertNotIn('receipt',body)
        for payload in [self.payload,dict(self.payload,request_id=str(uuid.uuid4()))]:
            self.assertEqual(self.client.call(delivery.SEND,payload)['status'],'accepted')
            self.assertEqual(self.client.call(delivery.SEND+'?request_id='+payload['request_id'])['status'],'accepted')
        self.assertEqual(self.cli.call_count,2)
        self.login('second').call(delivery.SEND+'?request_id='+self.payload['request_id'],expected=404)
        audit=' '.join(r[0] for r in self.db.execute('SELECT details FROM erp_trace'))
        for private in (self.payload['receipt'],PERSON,'00000000','om_botresult'):
            self.assertNotIn(private,audit)

    def test_client_cannot_direct_delivery(self):
        for extra in [dict(open_id=PERSON),dict(chat_id='oc_test'),dict(card={}),dict(confirm=False)]:
            self.client.call(delivery.SEND,dict(self.payload,**extra),expected=400)
        self.client.call(delivery.SEND,self.payload,expected=403,use_csrf=False)
        self.login('second').call(delivery.SEND,self.payload,expected=409)
        self.client.call(delivery.SEND,dict(self.payload,receipt=''),expected=409)
        with self.db:
            self.db.execute("UPDATE employee_feishu_links SET binding_id='changed',open_id='ou_rebound' WHERE user_id=1")
        self.client.call(delivery.SEND,self.payload,expected=409)
        self.client.call(identity.API,{'action':'unbind'})
        self.client.call(delivery.SEND,self.payload,expected=403)
        self.cli.assert_not_called()

    def test_online_error_does_not_resend(self):
        self.cli.side_effect=[IDENTITY,TimeoutError()]
        for _ in range(2):
            result=self.client.call(delivery.SEND,self.payload)
            self.assertEqual(result['status'],'unknown')
        self.assertEqual(self.cli.call_count,2)

    def test_unsafe_card_wrong_application_and_identity(self):
        self.assertFalse(bridge._safe_card({'schema':'2.0','config':{'enable_forward':False},
                                          'body':{'elements':[{'tag':'markdown'}]}}))
        self.cli.side_effect=[dict(IDENTITY,appId='cli_other')]
        with self.assertRaises(ValueError):
            bridge._bot(identity._config())
        with self.assertRaises(ValueError):
            bridge.dispatch(dict(action='exchange',app_id=APP,tenant_key='other'))
        self.assertEqual(self.cli.call_count,1)

    def test_private_chat_queries_as_employee(self):
        message=bridge.envelope(identity._config(),self.event)
        for _ in range(2):
            self.assertEqual(bridge.inbox(message)['status'],'accepted')
        self.assertEqual(self.cli.call_count,2)
        with self.db:
            self.db.execute('INSERT INTO staff_ad_scopes VALUES(1,1,1)')
        with self.assertRaises(server.ResponseError):
            bridge.inbox(message)
        self.assertEqual(self.cli.call_count,2)

    def test_ignores_groups_bots_forged_events_and_revocations(self):
        for extra in [dict(chat_type='group'),dict(sender_type='app'),dict(message_type='image'),
                      dict(create_time='1000000000000'),dict(sender_id='oc_group')]:
            with self.assertRaises(ValueError):
                bridge.envelope(identity._config(),dict(self.event,**extra))
        valid=bridge.envelope(identity._config(),self.event)
        with self.assertRaises(ValueError):
            bridge.inbox(dict(valid,tenant_key='unexpected'))
        with self.assertRaises(server.ResponseError):
            bridge.inbox(bridge.envelope(identity._config(),dict(self.event,content='广告消耗',sender_id='ou_employee2')))
        with self.db:
            self.db.execute('DELETE FROM employee_feishu_links WHERE user_id=1')
        with self.assertRaises(server.ResponseError):
            bridge.inbox(valid)
        self.cli.assert_not_called()

    def test_exchange_relay_only_releases_identity(self):
        with patch.object(identity,'_identity',return_value=dict(tenant_key=TENANT,name='某某',open_id=PERSON)):
            self.assertEqual(delivery.exchange('fixture','verifier')['open_id'],PERSON)
        self.rpc.side_effect=lambda *a: dict(tenant_key=TENANT,name='某某',open_id=PERSON,token='forbidden')
        with self.assertRaises(identity.Denied):
            delivery.exchange('fixture','verifier')
        self.cli.assert_not_called()
