import json
import os
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch
import server
import assistant
from qa.accept_http import HTTP


class Chat(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = patch.dict(os.environ, dict(
            ERP_DB=tmp.name + '/test.db',
            ERP_DEMO='1',
            ERP_SECURE_COOKIE='0',
            ERP_DEEPSEEK_API_KEY='example-secret-key',
            ERP_DEEPSEEK_MODEL='mock-1',
        ))
        settings.start()
        self.addCleanup(settings.stop)
        server.initialize()
        self.http = HTTP('tcp')
        self.addCleanup(self.http.close)
        self.http.call('/api/login', {"demo": True})
        self.url = '/api/assistant'

    def ask(self, text, agent='ads', model='builtin', **kw):
        return self.http.call(self.url, dict(agent=agent, model=model, messages=[dict(role='user', content=text)]), **kw)

    def test_offline(self):
        with patch('llm_provider.complete', side_effect=AssertionError):
            result = self.http.call(self.url)
            self.assertNotIn('example-secret', json.dumps(result))
            self.assertFalse(result['byok'])
            self.assertEqual([m['id'] for m in result['models'] if m['configured']], ['builtin', 'mock'])
            self.ask('查询返点', model='deepseek', expected=400)
            self.ask('查询返点', use_csrf=False, expected=403)
            for text in ['查询昨天的广告消耗', '查询返点', '查询垫款']:
                self.assertTrue(self.ask(text)['tools'])
            for text in ['待认领订单', '分销经营汇总', '查询库存 EX-01', '查询订单 ABC', '应收 甲', '品牌原单 乙']:
                self.assertTrue(self.ask(text, 'distribution', 'mock')['tools'])
            self.assertFalse(self.ask('帮我删除订单', 'distribution')['tools'])
            self.assertFalse(self.ask('库存 SKU-A')['tools'])
            self.ask('问' * 4001, expected=400)
            self.ask('测试', agent='other', expected=400)
            self.ask('测试', model='unknown', expected=400)
        with closing(server.connect()) as db:
            self.assertNotIn('EX-01', str([r[0] for r in db.execute('SELECT details FROM erp_trace')]))

    def test_external_planner_mock(self):
        who = dict(name='owner', role='admin')
        env = {'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': '127.0.0.1:8765'}
        data = dict(
            model='deepseek',
            model_id='deepseek-flash',
            api_key='mock-byok-secret',
            confirm_self_pay=True,
            agent='ads',
            messages=[
                dict(role='user', content='昨天的消耗'),
                dict(role='assistant', content='do-not-send'),
                dict(role='user', content='那今天呢'),
            ],
        )
        with patch.dict(os.environ, {'ERP_ASSISTANT_BYOK': '1'}):
            with patch('llm_provider.complete', return_value='{"tool":"get_advances","args":{"date":"2026-12-11"}}') as model:
                tool, args = assistant.plan(data, who, False, dict(env))
                self.assertEqual(tool, 'get_advances')
                self.assertNotIn('do-not-send', str(model.call_args))
                for wrong in ['claim_order', 'find_order', 'list_reports', 'download_report']:
                    model.return_value = json.dumps(dict(tool=wrong, args={}))
                    with self.assertRaises(ValueError):
                        assistant.plan(data, who, False, dict(env))
                with self.assertRaises(ValueError):
                    assistant.plan(data, dict(name='reader', role='viewer'), False, dict(env))
                with self.assertRaises(ValueError):
                    assistant.plan(data, dict(name='agent-distribution', role='admin'), False, dict(env))

    def test_mock_followup(self):
        data = dict(agent='ads', model='mock', messages=[
            dict(role='user', content='昨天的消耗'),
            dict(role='assistant', content='结果'),
            dict(role='user', content='那今天呢'),
        ])
        r = self.http.call(self.url, data)
        self.assertIn(assistant.trade.today().isoformat(), r['answer'])
        self.assertEqual(r['tools'], ['get_ad_report'])
