"""WSGI HTTP coverage for employee-owned, per-table analysis. No external requests."""
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import jackyun_report
from qa.accept_http import HTTP
import server
from test_inventory_catalog import item, seed
from test_llm_provider import Response


URL = '/api/assistant'
KEY = 'sk-mocked-key-synthetic-5678'
SKU = 'QA-Private-SKU-01'
DAY = '2026-01-04'
ACCOUNT = '099999999999991221'
QUESTION = '分析本页，请注明异常行号'
ANSWER = '第 1 行可用库存偏低，核实分仓锁定。'


class EmployeeView(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.stock = root / 'inventory.json'
        self.publish_stock(1)
        ads = root / 'feed.json'
        ads.write_text(json.dumps(dict(version=1, days={DAY: [dict(
            advertiser_id=ACCOUNT, advertiser_name='名称保密', customer='客户保密',
            company_id='1234567', cost_cents=56789, bid_cents=987, mismatch=False)]})))
        self.password = secrets.token_urlsafe(24)
        settings = dict(ERP_DB=str(root / 'test.sqlite'), ERP_DEMO='0', ERP_COMPACT_ONLY='1',
                        ERP_ADMIN_USER='owner', ERP_ADMIN_PASSWORD=secrets.token_urlsafe(24),
                        ERP_AGENT_FILE=str(ads), ERP_AGENT_READER='employee-a',
                        ERP_JKY_INVENTORY_FILE=str(self.stock), ERP_ASSISTANT_BYOK='1',
                        ERP_EMPLOYEE_BYOK='1')
        env = patch.dict(os.environ, settings, clear=True)
        env.start()
        self.addCleanup(env.stop)
        # Keep HTTP('pair') local. Any provider traffic is intercepted before DNS.
        provider = patch('llm_provider.http.client.HTTPSConnection')
        self.https = provider.start()
        self.addCleanup(provider.stop)
        self.conn = self.https.return_value
        self.conn.getresponse.side_effect = AssertionError('unapproved cloud request')
        server.initialize()
        with closing(server.connect()) as db, db:
            for name in ('employee-a', 'employee-b'):
                db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                           (name, server.hash_password(self.password)))
        self.employee = self.login('employee-a')
        self.report = self.employee.call(URL, dict(agent='distribution', model='builtin',
                    messages=[dict(role='user', content='库存 ' + SKU)]))
        self.card = self.report['detail']['card']
        self.assertEqual(len(self.card['rows']), 8)
        self.payload = self.analysis(self.report, 'distribution')

    def publish_stock(self, first):
        stock = seed(9)
        stock['rows'] = [item(i, first if not i else i + 1, goodsNo=SKU, goodsName='测试隐私商品',
                              currentQuantity=20, lockedQuantity=20 - (first if not i else i + 1))
                         for i in range(9)]
        jackyun_report.publish(self.stock, stock)

    def login(self, name):
        client = HTTP('pair')
        self.addCleanup(client.close)
        who = client.call('/api/login', dict(username=name, password=self.password))
        self.assertEqual(who['role'], 'viewer')
        return client

    def analysis(self, report, agent):
        options = self.employee.call(URL)
        self.assertTrue(options['analysis'] and options['byok'])
        provider = next(m for m in options['models'] if m['configured'] and m['id'] == 'deepseek')
        return dict(agent=agent, model=provider['id'], model_id=provider['default_model'],
                    query=report['detail']['card']['query'], receipt=report['receipt'],
                    confirm_analysis=True, confirm_self_pay=True, api_key=KEY,
                    messages=[dict(role='user', content=QUESTION)])

    @staticmethod
    def response():
        return Response(json.dumps({'choices': [{'message': {'content': ANSWER}}]}).encode())

    def assert_clean_trace(self):
        with closing(server.connect()) as db:
            events = db.execute('SELECT result,object,details FROM erp_trace WHERE action=?', (URL,)).fetchall()
            self.assertTrue(events)
            audit = repr([tuple(r) for r in events])
            for value in (SKU, KEY, QUESTION, ANSWER, self.payload['receipt'], ACCOUNT, '客户保密',
                          '测试隐私商品', self.employee.csrf, self.payload['model_id']):
                self.assertNotIn(value, audit)

    def test_approved_visible_page_only_and_no_logged_content(self):
        self.employee.call(URL, self.payload, use_csrf=False, expected=403)
        for change in (dict(confirm_self_pay=False), dict(confirm_analysis=False),
                       dict(card=self.card), dict(messages=[dict(role='user', content=KEY)])):
            self.employee.call(URL, dict(self.payload, **change), expected=400)
        self.https.assert_not_called()
        self.conn.getresponse.side_effect = self.response
        result = self.employee.call(URL, self.payload)
        self.assertEqual(result['analysis'], ANSWER)
        self.assertEqual(result['detail']['card'], self.card)
        self.assertNotIn(KEY, str(result))
        self.conn.request.assert_called_once()
        params = self.conn.request.call_args.kwargs
        self.assertEqual(params['headers']['Authorization'], 'Bearer ' + KEY)
        body = json.loads(params['body'])
        self.assertEqual(len(body['messages']), 2)
        prompt = json.loads(body['messages'][1]['content'])
        self.assertEqual(prompt['问题'], QUESTION)
        self.assertTrue(prompt['表格']['仅部分记录'])
        rows = prompt['表格']['本页明细']
        self.assertEqual([r['正品可用'] for r in rows], list(range(1, 9)))
        for hidden in (SKU, KEY, '测试隐私商品', '测试仓', self.employee.csrf, self.payload['receipt']):
            self.assertNotIn(hidden, str(body))
        self.assert_clean_trace()

    def test_stale_swapped_and_changed_page_are_rejected_before_billing(self):
        for receipt in (None, '', self.report['receipt'] + '0'):
            self.employee.call(URL, dict(self.payload, receipt=receipt), expected=409)
        # Move only verification time, not the login session clock.
        with patch('employee_delivery.time') as clock:
            clock.time.return_value = int(self.report['receipt'].split('.')[0]) + 601
            self.employee.call(URL, self.payload, expected=409)
        self.employee.call(URL, dict(self.payload, query=dict(self.card['query'], offset=8)), expected=409)
        self.publish_stock(17)
        self.employee.call(URL, self.payload, expected=409)
        self.https.assert_not_called()
        self.assert_clean_trace()

    def test_same_role_other_user_and_same_user_other_session_are_rejected(self):
        for username in ('employee-b', 'employee-a'):
            other = self.login(username)
            self.assertTrue(other.call(URL)['analysis'])
            report = other.call(URL, dict(agent='distribution', query=self.card['query']))
            self.assertEqual(report['detail']['card'], self.card)
            self.assertNotEqual(report['receipt'], self.report['receipt'])
            other.call(URL, self.payload, expected=409)
        self.https.assert_not_called()
        self.assert_clean_trace()

    def test_permissions_changed_while_waiting_for_provider(self):
        def restrict():
            with closing(server.connect()) as db, db:
                db.execute("""INSERT INTO staff_ad_scopes(user_id,restricted,version)
                            SELECT id,1,1 FROM erp_users WHERE name='employee-a'""")
            return self.response()
        self.conn.getresponse.side_effect = restrict
        err = self.employee.call(URL, self.payload, expected=403)
        self.assertNotIn(ANSWER, str(err))
        self.assertNotIn('detail', err)
        self.employee.call(URL, self.payload, expected=403)
        self.conn.request.assert_called_once()
        self.assert_clean_trace()

    def test_unauthorized_ads_not_exposed_even_with_a_real_receipt(self):
        query = dict(agent='ads', query=dict(tool='get_ad_report', args=dict(date=DAY)))
        report = self.employee.call(URL, query)
        self.assertEqual(report['detail']['card']['rows'][0]['advertiser_id'], ACCOUNT)
        other = self.login('employee-b')
        self.assertNotIn('ads', other.call(URL)['agents'])
        other.call(URL, query, expected=403)
        other.call(URL, self.analysis(report, 'ads'), expected=403)
        self.https.assert_not_called()
        self.assert_clean_trace()

    def test_provider_failure_is_sanitized_and_never_retried(self):
        self.conn.getresponse.side_effect = None
        self.conn.getresponse.return_value = Response((KEY + ANSWER).encode(), 401)
        err = self.employee.call(URL, self.payload, expected=400)
        self.assertNotIn(KEY, str(err))
        self.assertNotIn(ANSWER, str(err))
        self.conn.request.assert_called_once()
        self.assert_clean_trace()
