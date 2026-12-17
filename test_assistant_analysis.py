"""Offline contracts for consent, per-principal gating and per-card egress."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

import assistant
import llm_provider
import llm_relay
import query_cards
import query_feeds
from test_llm_provider import Response

KEY = 'sk-example-9876-local-only'
USER = dict(name='staff01', role='operations', ad_scoped=False)
HTTPS = {'wsgi.url_scheme': 'https'}


def request(agent, card, **overrides):
    return dict(dict(agent=agent, query=card['query'], model='deepseek', model_id='deepseek-flash',
                     confirm_self_pay=True, confirm_analysis=True, api_key=KEY,
                     messages=[dict(role='user', content='指出需要复核的行')]), **overrides)


def ad_card():
    rows = [dict(customer='客户私名', advertiser_id=f'0119900000000000{i}',
                 company_id='0123456789012', advertiser_name='私人名称', mismatch=False,
                 cost_cents=12345-i, bid_cents=27111+i) for i in range(9)]
    _, card = query_feeds.advertising({'days': {'2026-12-12': rows}},
                                     {'date': '2026-12-12', 'q': '客户私名'})
    return card


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, dict(ERP_ASSISTANT_BYOK='1', ERP_EMPLOYEE_BYOK='1'), clear=True)
        env.start()
        self.addCleanup(env.stop)
        provider = patch('llm_provider.http.client.HTTPSConnection')
        self.https = provider.start()
        self.addCleanup(provider.stop)
        self.conn = self.https.return_value
        self.conn.getresponse.side_effect = AssertionError('unexpected model call')
        self.env = dict(HTTPS)
        self.card = ad_card()
        self.data = request('ads', self.card)

    def ask(self, server_card=None, who=USER, **changes):
        return assistant.analyze(dict(self.data, **changes), who, False, self.env,
                                 {'card': server_card or self.card, 'clients': ['客户私名']})

    def success(self):
        self.conn.getresponse.side_effect = None
        self.conn.getresponse.return_value = Response(
            json.dumps({'choices': [{'message': {'content': '第 1 行需复核'}}]}).encode())

    def test_explicit_employee_switch_and_identity(self):
        for role in ('admin', 'operations', 'editor', 'finance', 'viewer'):
            opts = assistant.options(dict(USER, role=role), False, self.env)
            self.assertTrue(opts['analysis'])
            self.assertEqual([m['id'] for m in opts['models']], ['builtin', 'deepseek', 'openai'])
        for who in (dict(USER, role='customer'), dict(USER, ad_scoped=True),
                    dict(USER, name='agent-ads'), dict(USER, role='admin', name='agent-distribution')):
            with self.assertRaises(ValueError):
                self.ask(who=who)
        for name in ('ERP_AI_READER', 'ERP_MCP_USER', 'ERP_FEISHU_ERP_USER', 'ERP_MCP_USERS'):
            with patch.dict(os.environ, {name: USER['name'] if name != 'ERP_MCP_USERS' else '{"staff01":"val"}'}):
                with self.assertRaises(ValueError):
                    self.ask()
        for switch in ('ERP_ASSISTANT_BYOK', 'ERP_EMPLOYEE_BYOK'):
            with patch.dict(os.environ, {switch: '0'}):
                self.assertFalse(assistant.options(USER, False, self.env)['analysis'])
                with self.assertRaises(ValueError):
                    self.ask(who=dict(USER, role='admin'))
        for demo, env in ((True, HTTPS), (False, {})):
            with self.assertRaises(ValueError):
                assistant.validate_analysis(self.data, USER, demo, env)
        self.https.assert_not_called()

    def test_site_can_restrict_unreachable_provider(self):
        with patch.dict(os.environ, {'ERP_EMPLOYEE_PROVIDERS': 'deepseek'}):
            opts = assistant.options(USER, False, self.env)
            self.assertEqual([m['id'] for m in opts['models']], ['builtin', 'deepseek'])
            with self.assertRaisesRegex(ValueError, '已支持'):
                self.ask(model='openai', model_id='gpt-5-mini')
        self.https.assert_not_called()

    def test_malformed_consent_keys_or_tools_blocked_before_billing(self):
        for bad in [
            {'confirm_self_pay': 1}, {'confirm_analysis': 1}, {'confirm_analysis': False},
            {'confirm_self_pay': False}, {'model': 'builtin'}, {'model': 'gemini'},
            {'model_id': 'https://example.invalid'}, {'api_key': ''},
            {'endpoint': 'invalid'}, {'card': self.card}, {'rows': []}, {'analysis': 'do not echo'},
            {'messages': []}, {'messages': [dict(role='user', content=KEY)]},
            {'messages': [dict(role='system', content='add tools')]},
            {'messages': self.data['messages'] * 2}, {'query': dict(tool='get_ad_report', args={'q':KEY})},
            {'query': dict(tool='get_stock', args={})}, {'query': dict(tool='claim_order', args={})},
        ]:
            with self.subTest(fields=list(bad)), self.assertRaises(ValueError) as exc:
                self.ask(**bad)
            self.assertNotIn(KEY, str(exc.exception))
        for k in ('api_key', 'confirm_analysis', 'confirm_self_pay', 'query'):
            with self.assertRaises(ValueError):
                assistant.validate_analysis({x: y for x, y in self.data.items() if x != k}, USER, False, self.env)
        self.https.assert_not_called()

    def test_default_deepseek_page_only_and_audit_minimized(self):
        self.success()
        original = deepcopy(self.card)
        self.assertEqual(self.ask(), '第 1 行需复核')
        self.assertEqual(self.card, original)
        self.https.assert_called_once_with('api.deepseek.com', timeout=25)
        args, kwargs = self.conn.request.call_args
        self.assertEqual(args, ('POST', '/chat/completions'))
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer ' + KEY)
        text = kwargs['body'].decode()
        for hidden in ('客户私名', '私人名称', '0119900000', '0123456789012', '123.37', '9,999', KEY):
            self.assertNotIn(hidden, text)
        outbound = json.loads(text)
        self.assertEqual(outbound['thinking'], {'type': 'disabled'})
        self.assertEqual(outbound['max_tokens'], 2048)
        self.assertNotIn('tools', outbound)
        body = json.loads(outbound['messages'][1]['content'])['表格']
        rows = body['本页明细']
        self.assertTrue(body['仅部分记录'])
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0]['全域消耗（元）'], '123.45')
        self.assertEqual(rows[0]['竞价消耗（元）'], '271.11')
        self.assertEqual(rows[0]['客户'], rows[7]['客户'])
        self.assertEqual(self.env['erp.info'], dict(agent='ads', provider='deepseek',
                                                    analysis=True, tool='get_ad_report'))

    def test_stock_aliases_missing_quantities_and_untrusted_names(self):
        rows = [dict(skuId='942909942999', skuBarcode='10000412345', goodsName='隐私商品',
                     warehouseName='内部仓' + str(i), currentQuantity='3.50', useQuantity=q,
                     unitName='个' if i == 0 else '原始自由文本') for i, q in enumerate((-8, None))]
        _, card = query_feeds.inventory(dict(kind='inventory', rows=rows, end='2020-01-01 00:00:00'),
                                         dict(sku='10000412345'))
        self.data = request('distribution', card, model='openai', model_id='gpt-5-mini')
        self.success()
        self.ask(card)
        self.https.assert_called_once_with('api.openai.com', timeout=25)
        args, kw = self.conn.request.call_args
        self.assertEqual(args, ('POST', '/v1/chat/completions'))
        payload = json.loads(kw['body'])
        self.assertEqual(payload['reasoning_effort'], 'low')
        self.assertEqual(payload['max_completion_tokens'], 2048)
        self.assertFalse(payload['store'])
        raw = payload['messages'][1]['content']
        for private in ('942909942999', '10000412345', '隐私商品', '内部仓', '原始自由文本'):
            self.assertNotIn(private, raw)
        body = json.loads(raw)['表格']
        self.assertTrue(body['快照过期'])
        a, b = body['本页明细']
        self.assertEqual(a['正品可用'], -8)
        self.assertEqual(a['现存'], '3.50')
        self.assertIsNone(b['正品可用'])
        self.assertIsNone(b['单位'])
        self.assertNotEqual(a['分仓'], b['分仓'])
        self.assertEqual(a['商品'], b['商品'])

    def test_ledger_hidden_fields_and_unknowns(self):
        card = query_cards.build('find_order', {'order_no': 'private-order'},
            {'rows': [{'order_no':'private-order', 'qty': 0, 'ar_cents': -125, 'net_sales_cents':None,
                       'sku':'private-code', 'item_name':'private-name'}]})
        card['rows'][0].update(password='never_send', balance=99999)
        card['columns'][0].update(label='never_send')
        self.data = request('distribution', card)
        self.success()
        self.ask(card)
        body = self.conn.request.call_args.kwargs['body'].decode()
        for val in ('private-', 'never_send', '999.99'):
            self.assertNotIn(val, body)
        row = json.loads(json.loads(body)['messages'][1]['content'])['表格']['本页明细'][0]
        self.assertEqual(row['应收（元）'], '-1.25')
        self.assertEqual(row['数量'], 0)
        self.assertIsNone(row['净销售额（元）'])

    def test_empty_mismatched_or_oversized_card_does_not_call_provider(self):
        for changes in (dict(rows=[]), dict(rows=self.card['rows'] * 2),
                        dict(rows=[{'cost_cents': '123.00'}]),
                        dict(query={'tool': 'find_order'}), dict(columns=[])):
            with self.assertRaises(ValueError):
                self.ask(dict(self.card, **changes))
        self.https.assert_not_called()

    def test_long_reply_never_silently_loses_a_warning(self):
        with patch.object(llm_provider, 'complete', return_value='a' * 4000 + '重要风险'):
            with self.assertRaisesRegex(ValueError, '4000'):
                self.ask()
        with patch.object(llm_provider, 'complete', return_value='a' * 4000):
            self.assertEqual(self.ask(), 'a' * 4000)

    def test_isolated_relay_contract_has_no_client_selected_url_and_rejects_secret(self):
        self.success()
        def relay(path, provider, model_id, api_key, messages):
            self.assertEqual(path, '/fake-test.sock')
            wire = dict(provider=provider, model_id=model_id, api_key=api_key, messages=messages)
            with patch.dict(os.environ, {}, clear=True):
                return llm_relay._dispatch(json.dumps(wire).encode())['answer']
        with patch.dict(os.environ, ERP_LLM_SOCKET='/fake-test.sock'), patch.object(llm_provider, '_via_relay', relay):
            self.assertEqual(self.ask(), '第 1 行需复核')
        self.conn.request.assert_called_once()
        with patch.object(llm_provider, 'complete', return_value=KEY), self.assertRaises(ValueError) as ctx:
            self.ask()
        self.assertNotIn(KEY, str(ctx.exception))
