"""Offline checks only. The fixed signature uses synthetic public test inputs."""
from datetime import datetime, timedelta
from decimal import Decimal
import http.client
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import jackyun_api as api
import jky_financial
import order_snapshot


APP = {'app_key': '12345678', 'app_secret': 'devSecrEt'}
BARCODE = {'skuBarcode': '测试 A&+%1', 'pageIndex': 0, 'pageSize': 100}


class JackyunTransportTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(http.client, 'HTTPSConnection')
        self.https = patcher.start()
        self.addCleanup(patcher.stop)
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.getheader.side_effect = lambda key, default=None: default
        self.response.read.return_value = b'{"code":200,"result":{"data":[]}}'

    def test_official_tool_signature_and_request(self):
        # Checked in the public signature tool at developer/refactored/document.html.
        with patch.object(api, 'datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 16, 10, 11, 12)
            api.call(api.STOCK, BARCODE, APP)
        self.assertEqual(clock.now.call_args.args[0].utcoffset(None), timedelta(hours=8))
        self.https.assert_called_once_with('open.jackyun.com', timeout=35)
        request = self.conn.request.call_args
        self.assertEqual(request.args, ('POST', '/open/openapi/do'))
        self.assertTrue(request.kwargs['headers']['Content-Type'].startswith('application/x-www-form-urlencoded'))
        encoded = request.kwargs['body'].decode('ascii')
        self.assertNotIn(APP['app_secret'], encoded)
        self.assertEqual(parse_qs(encoded, strict_parsing=True), {
            'appkey': ['12345678'], 'method': [api.STOCK], 'version': ['v1.0'],
            'contenttype': ['json'], 'timestamp': ['2026-12-16 10:11:12'],
            'bizcontent': ['{"skuBarcode":"测试 A&+%1","pageIndex":0,"pageSize":100}'],
            'sign': ['42529ee8807089e77e2c39e063b613ce'],
        })
        self.response.read.assert_called_once_with(24_000_001)
        self.response.close.assert_called_once()
        self.conn.close.assert_called_once()

    def test_existing_jobs_can_use_their_original_parameters(self):
        begin, end = '2026-01-01 00:00:00', '2026-01-01 23:59:59'
        params = dict(gmtModifiedStart=begin, gmtModifiedEnd=end, pageIndex=0, pageSize=100)
        api.call(api.STOCK, params, APP)
        self.response.read.return_value = b'{"code":"200","result":{"data":{"trades":[]}}}'
        with patch.object(order_snapshot, '_now', return_value=datetime(2026, 1, 2)):
            result = order_snapshot.collect(begin, end, lambda p: api.call(order_snapshot.METHOD, p, APP), page_size=200)
        self.assertEqual(result['rows'], [])
        cfg = dict(companyId='12345', payable='11,22', sales='18')
        now = datetime(2026, 1, 2)
        _, plans = jky_financial._requests(jky_financial._current(cfg, now), now)
        for kind, (params, _, _) in plans.items():
            request = dict(params, pageIndex=0, pageSize=50)
            api.call(jky_financial.METHODS[kind], request, APP, timeout=45)
            self.response.read.assert_called_with(8_000_001)
            sent = parse_qs(self.conn.request.call_args.kwargs['body'].decode('ascii'))
            self.assertEqual(json.loads(sent['bizcontent'][0]), request)
        self.assertEqual(self.https.call_count, 6)

    def test_scope_and_input_validation_before_network(self):
        page = dict(pageIndex=0, pageSize=10)
        for method, params in [
                ('erp.stockin.confirm', BARCODE), ('fin.contact.listcontactunits', BARCODE),
                (api.STOCK, page), (api.STOCK, dict(BARCODE, pageSize=101)),
                (api.STOCK, dict(BARCODE, skuBarcode=','.join(['A']*16))),
                (api.STOCK, dict(BARCODE, pageIndex=float('nan'))),
                (api.SALES, dict(page, startModified='a', endModified='b', fields='tradeId,receiverPhone')),
                ('fin-fbs.unitbalance.get', page),
                ('fin-fbs.billinfo.allpayablelist', dict(page, companyId='123', pageSize=51)),
        ]:
            with self.subTest(method=method), self.assertRaises(ValueError):
                api.call(method, params, APP)
        for app in [None, {}, {'app_key': '123'}, dict(APP, app_secret=' ')]:
            with self.assertRaises(ValueError):
                api.call(api.STOCK, BARCODE, app)
        with self.assertRaises(ValueError):
            api.call(api.STOCK, BARCODE, APP, timeout=0)
        self.https.assert_not_called()

    def test_money_and_long_identifiers_are_exact(self):
        self.response.read.return_value = (
            b'{"code":200,"result":{"data":{"id":9999999999999999999,"amount":123456789012.34,"other":null}}}')
        row = api.call(api.STOCK, BARCODE, APP)['result']['data']
        self.assertEqual(row, dict(id=9999999999999999999, amount=Decimal('123456789012.34'), other=None))

    def test_no_redirect_no_retry_no_vendor_error_leaks(self):
        self.response.status = 302
        with self.assertRaises(OSError):
            api.call(api.STOCK, BARCODE, APP)
        self.https.assert_called_once()
        self.response.read.assert_not_called()
        self.conn.close.assert_called_once()
        self.conn.request.side_effect = http.client.BadStatusLine('private-raw-data')
        with self.assertRaises(OSError) as caught:
            api.call(api.STOCK, BARCODE, APP)
        self.assertNotIn('private', str(caught.exception))
        self.assertEqual(self.conn.close.call_count, 2)

    def test_known_null_error_is_distinct_and_does_not_echo_identifiers(self):
        err = dict(code=500, subCode='0030099009', msg='空指针异常', result=dict(contextId='private'))
        for data, expected in [(err, api.UpstreamNullError), (dict(err, msg='private'), OSError),
                               (dict(err, subCode='other'), OSError)]:
            self.response.read.return_value = json.dumps(data).encode()
            with self.assertRaises(expected) as caught:
                api.call('fin-fbs.unitbalance.get', dict(companyIds='123', pageIndex=0, pageSize=50), APP)
            self.assertIs(type(caught.exception), expected)
            self.assertNotIn('private', str(caught.exception))
            self.assertNotIn('0030099009', str(caught.exception))

    def test_invalid_json_duplicate_keys_and_truncated_response_rejected(self):
        for raw in (b'', b'private', b'[]', b'{"code":200}', b'{"code":200,"result":{"x":NaN}}',
                    b'{"code":200,"result":{"y":4,"y":5}}', b'{"code":200,"result":{"x":"\xff"}}'):
            self.response.read.return_value = raw
            with self.assertRaises(ValueError) as caught:
                api.call(api.STOCK, BARCODE, APP)
            self.assertNotIn('private', str(caught.exception))
        with patch.dict(api.LIMITS, {api.STOCK: (100, 10)}):
            self.response.read.return_value = b'{"code":200,"result":{}}'
            with self.assertRaises(ValueError):
                api.call(api.STOCK, BARCODE, APP)
            self.response.read.assert_called_with(11)
        self.response.getheader.side_effect = lambda key, default=None: '40' if key == 'Content-Length' else default
        with self.assertRaises(OSError):
            api.call(api.STOCK, BARCODE, APP)
