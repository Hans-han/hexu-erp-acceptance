from contextlib import contextmanager, redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import settlement_gateway_sync as sync


DAY = '2025-01-01'
ROW = dict(ref='PAY1',side='ar',party='甲',paid_on=DAY,order_source_id='O1',
           amount=100,direction='normal',voucher_total=300)
SECOND = dict(ROW,order_source_id='O2',amount=200)
BASE = dict(kind='payments',code=0,unit='fen',currency='CNY',start=DAY,end=DAY,
            snapshot='S1',total=2)
ONE = dict(BASE,page=1,rows=[ROW],next_cursor='abc')
TWO = dict(BASE,page=2,rows=[SECOND],next_cursor=None)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.feed = Path(tmp.name)

    def fetch(self, *pages):
        replies = iter(pages)
        def get(req,timeout):
            self.assertEqual(req.get_method(),'GET')
            self.assertEqual(req.get_header('Authorization'),'Bearer token')
            self.assertNotIn('token',req.full_url)
            reply = next(replies)
            if reply.get('page')==2:
                self.assertIn('cursor=abc',req.full_url)
                self.assertIn('snapshot=S1',req.full_url)
            fp=io.BytesIO(json.dumps(reply).encode())
            fp.status=200
            return fp
        return sync.collect('payments',DAY,DAY,'https://test.invalid/api','token',get)

    def test_split_voucher_canonical_and_not_auto_imported(self):
        rows = self.fetch(ONE,TWO)
        raw = sync.batch('payments',DAY,DAY,rows)
        self.assertEqual(raw,sync.batch('payments',DAY,DAY,rows[::-1]))
        path = sync.stage(self.feed,'payments',raw)
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertEqual(path,sync.stage(self.feed,'payments',raw))
        self.assertEqual(path.parent,self.feed/'review'/'payments')
        self.assertFalse((self.feed/'payments').exists())

    def test_incomplete_invalid_or_changed_snapshot(self):
        for last in (dict(TWO,snapshot='S2'),dict(TWO,next_cursor='abc'),
                     dict(TWO,rows=[]),dict(TWO,total=3),dict(TWO,unit='yuan')):
            with self.assertRaises(ValueError):
                self.fetch(ONE,last)
        for bad in (dict(SECOND,party='乙'),dict(SECOND,account='sensitive'),
                    dict(SECOND,amount=201),dict(SECOND,amount=True),ROW):
            with self.assertRaises(ValueError):
                sync.batch('payments',DAY,DAY,[ROW,bad])

    def test_refund(self):
        row = dict(source_id='R1',order_source_id='S1',occurred_on=DAY,qty=1,
                   retail_amount=1000,ar_amount=900,ap_amount=800,restock=0)
        self.assertIn('R1',sync.batch('refunds',DAY,DAY,[row]))
        for rows in ([row,row],[dict(row,note='personal')],[dict(row,occurred_on='2025-01-02')]):
            with self.assertRaises(ValueError):
                sync.batch('refunds',DAY,DAY,rows)

    def test_review_only_and_resume(self):
        raw = sync.batch('payments',DAY,DAY,[ROW,SECOND])
        path = sync.stage(self.feed,'payments',raw)
        posted = []
        class Client:
            dual = 0
            @contextmanager
            def session(self,user,password):
                yield dict(role='finance',csrf='abc')
            def request(self,path,**kwargs):
                if path=='/api/finance-control':
                    return dict(dual=self.dual)
                posted.append((path,kwargs))
                return dict(pending_approval=44)
        client = Client()
        with self.assertRaises(ValueError):
            sync.submit(client,'finance','pass','payments',path)
        self.assertEqual(posted,[])
        client.dual = 1
        for _ in range(2):
            self.assertEqual(sync.submit(client,'finance','pass','payments',path),44)
        self.assertEqual(len(posted),1)
        self.assertEqual(posted[0][0],'/api/jobs/import')
        self.assertIs(posted[0][1]['data']['review_only'],True)

    def test_no_secrets_in_errors(self):
        stream=io.StringIO()
        with patch.dict(sync.os.environ,ERP_SETTLEMENT_GATEWAY_URL='https://test.invalid/'), \
             patch.object(sync,'secret',return_value='secret'), \
             patch.object(sync,'collect',side_effect=OSError('secret')),redirect_stderr(stream):
            self.assertEqual(sync.main(['payments','--start',DAY,'--end',DAY]),1)
        self.assertNotIn('secret',stream.getvalue())

    def test_erp_enforces_review_only_even_without_approval_setup(self):
        import os
        from test_server import Browser
        import server
        with patch.dict(os.environ,ERP_DB=str(self.feed/'erp.sqlite3'),ERP_DEMO='1'):
            server.initialize()
            browser = Browser()
            self.assertEqual(browser.call('/api/login',dict(demo=True),host='localhost')[0],200)
            body = dict(kind='payments',review_only=True,text=sync.batch('payments',DAY,DAY,[ROW,SECOND]))
            status,result = browser.call('/api/jobs/import',body)
            self.assertEqual(status,409,result)
            self.assertEqual(browser.call('/api/finance-control')[1]['pending'],[])
