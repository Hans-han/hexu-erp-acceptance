"""Acceptance tests with isolated, synthetic fixtures. No network or provider credentials."""
import contextlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

import center
import jackyun_report as report
import server
from test_server import Browser


START, END = '2024-02-29 20:00:00', '2024-03-01 02:00:00'


def response(*rows):
    return dict(code=200, result=dict(data=dict(goodsStockQuantity=list(rows))))


def row(n, amount=0):
    return dict(warehouseCode='009', skuBarcode=f'{n:05}', useQuantity=amount, costPrice='private')


class JackyunInventory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'snapshot.json'

    def test_minimal_fields_zero_unknown_and_atomic_publish(self):
        data = report.collect(START, END, lambda _:response(row(1),row(2,None),row(3,'-1')))
        self.assertTrue(report.publish(self.path, data))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(report.publish(self.path, report.collect(START,END,lambda _:response())))
        saved = report.load_report(self.path)
        self.assertNotIn('private', str(saved))
        self.assertEqual([r['useQuantity'] for r in saved['rows']], [0,None,-1])
        self.assertEqual(saved['rows'][0]['skuBarcode'], '00001')
        with self.assertRaises(ValueError):
            report.publish(self.path, {**data, 'rows':[row(3,0.25)]})
        self.assertEqual(report.load_report(self.path), saved)

    def test_bounded_pagination_and_duplicates(self):
        batch = response(*(row(i) for i in range(50)))
        calls = []
        def fetch(req):
            calls.append(req)
            return batch if not req['pageIndex'] else response(row(51))
        with self.assertRaises(ValueError):
            report.collect(START, END, fetch)
        self.assertEqual(len(calls),1)
        self.assertEqual(len(report.collect(START, END, fetch, 2)['rows']),51)
        self.assertEqual(calls[-1],dict(gmtModifiedStart=START,gmtModifiedEnd=END,pageIndex=1,pageSize=50))
        with self.assertRaises(ValueError):
            report.collect(START, END, lambda _:batch, 2)

    def test_rejects_unbounded_queries_and_malformed_records(self):
        for start,end,cap in [(START,START,1),(END,START,1),(START,'2024-03-03 12:00:00',1),(START,END,21)]:
            with self.assertRaises(ValueError):
                report.collect(start,end,lambda _:self.fail('unexpected API call'),cap)
        for obj in [{'code':403}, {}, response(row(1, True)), response(row(1,'0.4')), response({}), response(row(1,2**53))]:
            with self.assertRaises(ValueError):
                report.collect(START, END, lambda _:obj)

    def test_reader_isolated_from_business_and_not_charged_on_refresh(self):
        pw = secrets.token_urlsafe(24)
        with patch.dict(os.environ, ERP_DB=str(self.path.with_suffix('.db')),ERP_DEMO='0',
                        ERP_ADMIN_USER='test-owner',ERP_ADMIN_PASSWORD=pw,ERP_JKY_INVENTORY_FILE=str(self.path)):
            server.initialize()
            b = Browser()
            url = '/api/trade/stock?include_jackyun=1'
            self.assertEqual(b.call(url)[0],401)
            with contextlib.closing(server.connect()) as db, db:
                db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES('read-only',?,'viewer')",
                           (server.hash_password(pw),))
            self.assertEqual(b.call('/api/login',{'username':'read-only','password':pw})[0],200)
            self.assertEqual(b.call('/api/trade/groups',{})[0],403)
            self.assertEqual(b.call('/api/trade/items',{})[0],403)
            self.assertEqual(b.call('/api/trade/window',{})[0],403)
            self.assertTrue(b.call(url)[1]['report_error'])
            data=report.collect(START,END,lambda _:response(row(1,7)))
            report.publish(self.path,data)
            with patch.object(report,'read_page',side_effect=AssertionError('no provider call')):
                for _ in range(2):
                    code, body=b.call(url)
                    self.assertEqual(code,200)
                    self.assertEqual(body['rows'],[])
                    self.assertFalse(body['stock_source']['configured'])
                    self.assertEqual(body['jackyun']['rows'][0]['useQuantity'],7)
            self.assertNotIn('jackyun',b.call('/api/trade/stock')[1])
            self.assertNotIn('jackyun',b.call(url+'&sku=other')[1])
            with contextlib.closing(server.connect()) as db, db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM tr_stock').fetchone()[0],0)
                db.execute("INSERT INTO platform_config(channel,version,config) VALUES('stock',2,'{}')")
                for version,action,state in [(1,'sync','success'),(2,'test','success'),(2,'preview','success')]:
                    db.execute("""INSERT INTO platform_runs(channel,version,actor,action,day,state,message,created_at,finished_at)
                        VALUES('stock',?,'qa',?,'2024-03-01',?,'','1','2')""",(version,action,state))
                self.assertTrue(center.stock_status(db)['previewed'])
                self.assertIsNone(center.stock_status(db)['last_sync'])
                db.execute("UPDATE platform_runs SET action='sync' WHERE action='test'")
                self.assertEqual(center.stock_status(db)['last_sync'],'2')
                db.execute("UPDATE platform_runs SET state='failed' WHERE action='sync'")
                self.assertTrue(center.stock_status(db)['last_failed'])
            self.path.write_text(json.dumps({'rows':[]}))
            self.assertTrue(b.call(url)[1]['report_error'])

    def test_integral_decimal_strings_do_not_round_fractional_stock(self):
        data = report.collect(START, END, lambda _:response(row(1,'16.00'),row(2,'-3.000'),row(3,'0.00')))
        self.assertEqual([r['useQuantity'] for r in data['rows']], [16,-3,0])
        for text in ('16.01','1e2','16.','NaN','-0.0000000000000001','9007199254740992.00'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                report.collect(START, END, lambda _:response(row(1,text)))
