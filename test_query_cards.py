"""Exercise chat and direct read-only cards with synthetic, offline WSGI requests."""
import json
import os
import secrets
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import jackyun_report
import server
import trade
import workbench_mcp
from test_inventory_catalog import item, seed
from test_server import Browser


URL = '/api/assistant'
ACCOUNT = '9900000000000000501'
DAY = '2026-01-04'
SKU = 'QA-SKU-042'


def request(agent, tool, args, offset=0):
    return dict(agent=agent, query=dict(tool=tool, args=args, offset=offset))


class QueryCards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.stock = folder / 'stock.json'
        self.report = folder / 'agent.json'
        self.publish_ads(480)
        snap = seed(10)
        snap['rows'] = [item(i, i - 1, goodsNo=SKU, currentQuantity='12.5',
                              skuName='规格' + str(i)) for i in range(10)]
        jackyun_report.publish(self.stock, snap)
        pw = secrets.token_urlsafe(24)
        for ctx in (
            patch.dict(os.environ, ERP_DB=str(folder / 'db'), ERP_DEMO='0',
                       ERP_ADMIN_USER='qa-owner', ERP_ADMIN_PASSWORD=pw,
                       ERP_AGENT_READER='qa-reader', ERP_AGENT_FILE=str(self.report),
                       ERP_JKY_INVENTORY_FILE=str(self.stock), ERP_ASSISTANT_BYOK='0'),
            patch('llm_provider.complete', side_effect=AssertionError('unexpected model call')),
            patch('jackyun_report.read_page', side_effect=AssertionError('unexpected upstream call')),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        server.initialize()
        with closing(server.connect()) as db, db:
            db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'viewer')",
                       ('qa-reader', server.hash_password(pw)))
        self.b = Browser()
        self.assertEqual(self.b.call('/api/login', dict(username='qa-reader', password=pw))[0], 200)

    def publish_ads(self, cost):
        def rows(amount):
            return [dict(advertiser_id=ACCOUNT, company_id='51', advertiser_name='专户甲',
                         customer='甲测试', cost_cents=amount, bid_cents=amount // 2, mismatch=False),
                    dict(advertiser_id='902', company_id='52', advertiser_name='专户乙',
                         customer='乙测试', cost_cents=9000, bid_cents=500, mismatch=False)]
        days = {'2026-01-01': rows(308), '2026-01-03': rows(0), DAY: rows(cost)}
        path = self.report.with_suffix('.tmp')
        path.write_text(json.dumps(dict(version=1, days=days)), encoding='utf-8')
        path.replace(self.report)

    def card(self, payload):
        status, result = self.b.call(URL, payload)
        self.assertEqual(status, 200, result)
        self.assertEqual(result['model'], 'builtin')
        self.assertTrue(result['answer'])
        card = result['detail']['card']
        self.assertEqual(card['version'], 1)
        self.assertEqual(result['tools'], [card['query']['tool']])
        for key in ('title', 'source', 'query', 'columns'):
            self.assertTrue(card[key], key)
        for row in card['rows']:
            self.assertTrue({col['key'] for col in card['columns']} <= row.keys())
        return card

    def chat(self, agent, text):
        return self.card(dict(agent=agent, model='builtin', messages=[dict(role='user', content=text)]))

    def test_piece_labels_are_only_applied_to_erp_views(self):
        stock_row = item(1, 34, goodsName='精华 10ml', skuName='默认规格', unitName='ml')
        settings = self.stock.with_name('units.json')
        rule = {k: stock_row[k] for k in ('ownerId', 'skuId', 'goodsNo', 'skuBarcode')}
        settings.write_text(json.dumps([dict(rule, capacityMl='10')]))
        env = patch.dict(os.environ, ERP_JKY_DISPLAY_UNITS_FILE=str(settings))
        env.start()
        self.addCleanup(env.stop)
        snapshot = seed(1)
        snapshot['rows'] = [stock_row]
        jackyun_report.publish(self.stock, snapshot)
        raw = self.stock.read_bytes()
        status, data = self.b.call('/api/trade/stock?include_jackyun=1')
        self.assertEqual(status, 200)
        row = data['jackyun']['rows'][0]
        self.assertEqual((row['displayUnit'], row['displaySpec'], row['unitName']), ('个', '10 ml', 'ml'))
        lookup = request('distribution', 'get_stock', {'sku': stock_row['skuBarcode']})
        card = self.card(lookup)
        self.assertEqual(card['chart']['unit'], '个')
        self.assertEqual((card['rows'][0]['skuName'], card['rows'][0]['unitName']), ('10 ml', '个'))
        settings.write_text('[]')
        self.assertEqual(self.card(lookup)['chart']['unit'], 'ml')
        self.assertEqual(self.stock.read_bytes(), raw)

    def test_ads_chat_requery_missing_day_zero_and_large_id(self):
        card = self.chat('ads', DAY + ' 广告消耗')
        self.assertEqual(card['query']['tool'], 'get_ad_report')
        self.assertTrue({'start', 'date', 'q'} <= {f['key'] for f in card['filters']})
        self.assertEqual(card['rows'], self.card(dict(agent='ads', query=card['query']))['rows'])
        args = dict(start='2026-01-01', date=DAY, balance_date=DAY, q=ACCOUNT)
        query = request('ads', 'get_ad_report', args)
        card = self.card(query)
        self.assertEqual(card['total'], 1)
        row = card['rows'][0]
        self.assertEqual(row['advertiser_id'], ACCOUNT)
        self.assertEqual((row['cost_cents'], row['bid_cents'], row['reported_days']), (788, 394, 3))
        self.assertNotIn('乙测试', str(card))
        self.assertEqual([v for _, v in card['chart']['points']], [308, None, 0, 480])
        by_name = self.chat('ads', '客户甲测试 2026-01-01 至 2026-01-04 的消耗')
        self.assertEqual(by_name['rows'], card['rows'])
        absent = self.card(request('ads','get_ad_report',dict(args,q='NO_MATCH')))
        self.assertEqual(absent['rows'], [])
        self.assertTrue(all(v is None for d,v in absent['chart']['points']))
        self.assertNotIn('0.00元', str(absent['metrics']))
        # Same path and size, different published snapshot.
        self.publish_ads(680)
        self.assertEqual(self.card(query)['chart']['points'][-1][1], 680)

    def test_stock_paging_and_editable_empty_result(self):
        original = self.stock.read_bytes()
        page = self.chat('distribution', '库存 ' + SKU)
        self.assertEqual((page['limit'], page['total'], len(page['rows'])), (8, 10, 8))
        filters = {f['key'] for f in page['filters']}
        self.assertIn('sku', filters)
        self.assertNotIn('date', filters)
        self.assertIn('warehouse', filters)
        rest = self.card(request('distribution', 'get_stock', dict(sku=SKU), 8))
        self.assertEqual(len(rest['rows']), 2)
        rows = page['rows'] + rest['rows']
        self.assertEqual(len(set(map(str, rows))), 10)
        self.assertTrue(any(-1 in row.values() for row in rows))
        self.assertIn('12.5', str(rows))
        single = self.card(request('distribution', 'get_stock', dict(sku=SKU, warehouse='001')))
        self.assertEqual(single['total'], 1)
        self.assertEqual(single['rows'][0]['useQuantity'], -1)
        by_code = self.chat('distribution', '库存 00000000还有多少？')
        self.assertEqual(single['rows'], by_code['rows'])
        empty = self.card(request('distribution', 'get_stock', dict(sku='NO-SUCH-SKU')))
        self.assertEqual((empty['total'], empty['rows']), (0, []))
        self.assertIn('sku', [f['key'] for f in empty['filters']])
        self.assertEqual(original, self.stock.read_bytes())
        with closing(server.connect()) as db:
            events = list(db.execute('SELECT details FROM erp_trace WHERE action=?', (URL,)))
            self.assertTrue(events)
            self.assertNotIn(SKU, str([r[0] for r in events]))

    def test_overview_stays_in_distribution(self):
        card = self.chat('distribution', '分销经营汇总')
        self.assertEqual(card['query']['tool'], 'get_overview')
        self.assertNotIn('千川', str(card))
        self.assertNotIn(ACCOUNT, str(card))

    def test_bad_snapshots_do_not_reuse_cached_data_or_switch_sources(self):
        for path, payload, private in (
            (self.stock, request('distribution', 'get_stock', dict(sku=SKU)), SKU),
            (self.report, request('ads', 'get_ad_report', dict(date=DAY, balance_date=DAY)), ACCOUNT),
        ):
            with self.subTest(path=path.name):
                self.assertTrue(self.card(payload)['rows'])
                path.write_text('{', encoding='utf-8')
                status, result = self.b.call(URL, payload)
                self.assertIn(status, (400, 503))
                self.assertNotIn(private, str(result))
                self.assertNotIn(str(path), str(result))

    def test_every_ledger_query_can_be_replayed_without_chat_or_keys(self):
        with patch.dict(os.environ, ERP_DB=str(self.stock.with_name('demo.db')), ERP_DEMO='1'):
            server.initialize()
            self.b = Browser()
            self.assertEqual(self.b.call('/api/login', {'demo': True}, host='localhost')[0], 200)
            with closing(server.connect()) as db:
                order = db.execute('SELECT * FROM tr_lines ORDER BY id LIMIT 1').fetchone()
            today = trade.today().isoformat()
            args = {
                'get_ad_report': dict(date=today, balance_date=today),
                'get_rebates': dict(date=today),
                'get_advances': dict(date=today),
                'get_overview': {},
                'list_pending_claims': {},
                'get_stock': dict(sku=order['sku']),
                'find_order': dict(order_no=order['order_no']),
                'get_settlement': dict(side='ar', party=order['client']),
                'get_supplier_bills': dict(brand=order['brand'], as_of=today),
                'get_dispatch_review': dict(order_id=order['id']),
            }
            for domain in ('distribution', 'ads'):
                for tool in workbench_mcp.AGENTS['agent-' + domain][1]:
                    with self.subTest(tool=tool):
                        card = self.card(request(domain, tool, args[tool]))
                        self.assertEqual(card['query']['tool'], tool)
                        again = self.card(dict(agent=domain, query=card['query']))
                        self.assertEqual(card['rows'], again['rows'])
                        self.assertNotIn(ACCOUNT, str(again))

    def test_session_and_read_scope(self):
        req = request('ads', 'get_ad_report', dict(date=DAY, balance_date=DAY))
        self.assertEqual(Browser().call(URL, req)[0], 401)
        self.assertEqual(self.b.call(URL, req, csrf=False)[0], 403)
        self.assertIn(ACCOUNT, str(self.card(req)))
        with patch.dict(os.environ, ERP_AGENT_READER='qa-other'):
            status, result = self.b.call(URL, req)
            self.assertIn(status, (200, 400, 403))
            self.assertNotIn(ACCOUNT, str(result))
            self.assertNotIn('甲测试', str(result))

    def test_strict_query_contract(self):
        args = dict(date=DAY, balance_date=DAY)
        req = request('ads', 'get_ad_report', args)
        for payload in (
            dict(req, agent='distribution'), dict(req, api_key='must-not-be-accepted'),
            dict(req, query=dict(req['query'], source='untrusted')),
            request('distribution', 'get_stock', dict(sku=SKU, date=DAY)),
            request('distribution', 'claim_order', dict(source_id='S', group_code='G')),
            request('ads', 'get_ad_report', dict(args, date='2026-02-30')),
            request('ads', 'get_ad_report', dict(args, start='2026-01-05')),
            request('ads', 'get_ad_report', dict(args, start='2025-12-01')),
            request('ads', 'get_ad_report', dict(args, unknown='invalid')),
            request('ads', 'get_ad_report', args, -1),
            request('ads', 'get_ad_report', args, True),
        ):
            with self.subTest(payload=payload):
                self.assertIn(self.b.call(URL, payload)[0], (400, 403))


    def test_paged_claims_do_not_stop_at_the_first_fifty(self):
        import fulfillment
        entries = [dict(order_no=f'QA-{i}', sku=SKU, qty=1) for i in range(62)]
        def page(db, offset, *unused):
            return dict(rows=entries[offset:offset+50], next_offset=offset+50 if offset+50<len(entries) else None)
        seen = []
        with patch.object(fulfillment, 'pending_page', side_effect=page):
            for off in range(0, len(entries), 8):
                c = self.card(request('distribution','list_pending_claims',{},off))
                self.assertEqual(c['has_more'], off+8 < len(entries))
                seen.extend(r['order_no'] for r in c['rows'])
        self.assertEqual(seen,[r['order_no'] for r in entries])

    def test_static_gzip_and_independent_cache_validators(self):
        from wsgiref.util import setup_testing_defaults
        import gzip
        def fetch(encoding, tag=''):
            env = dict(PATH_INFO='/static/compact-login.js', HTTP_ACCEPT_ENCODING=encoding, HTTP_IF_NONE_MATCH=tag)
            setup_testing_defaults(env)
            result = {}
            def capture(line, headers):
                result.update(code=line.split()[0],headers=dict(headers))
            data = b''.join(server.application(env,capture))
            return data,result['headers'],result['code']
        raw, h1, status = fetch('br,gzip;q=0.000')
        self.assertEqual(status, '200')
        compressed,h2,status = fetch('br, gzip;q=0.8',h1['ETag'])
        self.assertEqual(status, '200')
        self.assertEqual(h2['Vary'],'Accept-Encoding')
        self.assertEqual(h2['Content-Encoding'],'gzip')
        self.assertNotEqual(h1['ETag'], h2['ETag'])
        self.assertEqual(gzip.decompress(compressed), raw)
        self.assertLess(len(compressed), len(raw)//2)
        self.assertEqual(fetch('gzip',h2['ETag'])[2], '304')


    def test_summary_follows_current_page_and_missing_advance(self):
        rows = [dict(client=f'Client-{i}',due=DAY,amount=500,remaining=200,overdue=0) for i in range(10)]
        rows[-1]['remaining'] = None
        with patch.object(workbench_mcp,'read_tool',return_value=dict(rows=rows,date=DAY)):
            status, result = self.b.call(URL, request('ads','get_advances',dict(date=DAY),8))
        self.assertEqual(status,200)
        self.assertIn('Client-8',result['answer'])
        self.assertNotIn('Client-0',result['answer'])
        self.assertEqual(dict(result['detail']['card']['metrics'])['未回款总额'],'未知')
