"""Offline contract tests. No tenant, credential file, network or ledger access."""
from copy import deepcopy
import datetime as dt
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

import jky_financial as finance


def payload(data,**info):
    return dict(code=200,result=dict(data=data,**info))


class FinanceSnapshotTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file=Path(temp.name)/'finance.json'
        clock=patch.object(finance,'_now',return_value=dt.datetime(2026,1,5,1))
        self.now=clock.start()
        self.addCleanup(clock.stop)
        self.company='9123456789012345678'
        self.sources={key:dict(start='2026-01',end='2026-01') for key in finance.DIMENSIONS}
        for key,source in [('payable','11,22'),('sales','18')]:
            self.sources[key]=dict(start='2026-01-02 00:00:00',end='2026-01-03 23:59:59',billSource=source)
        self.config=dict(companyId=self.company,sources=self.sources)
        shared=dict(companyId=self.company,companyName='甲公司',unitName='乙单位',
                    createUserName='omit_this',settAccName='omit_this',textLine='omit_this')
        self.balance=dict(shared,fc_code='CNY',endPeriodBalance=Decimal('-1.23'),availableBalance=0,unitId='987')
        bill=dict(shared,billDate='2026-01-02 05:00:00',createDate='2026-01-03 09:00:00',wfSign='1')
        self.payable=dict(bill,id='7',billNum='YF01',billSource='22',status=3,
                          recInTrValue=10,payOutTrValue='0.20',paymentDetailList=[dict(fcName='人民币',remark='omit_this')])
        self.sales=dict(bill,billId='8',billNum='XS01',billSource='18',billType=44,
                        billDate='2025-12-25 19:00:00',fcCode='CNY',trValue='12.34',auditDate='2026-01-03 10:00:00')
        self.requests=[]

    def fetch(self,method,query):
        self.requests.append((method,query))
        row={'fin-fbs.unitbalance.get':self.balance,'fin-fbs.billinfo.allpayablelist':self.payable,
             'fin-fbs.billtranssale.listreceivablespay':self.sales}[method]
        return payload([row],totalResults=1)

    def read(self,kind='customer_balance',**params):
        return finance.read(self.file,dict(kind=kind,**params))

    def test_separate_scopes_values_and_privacy(self):
        counts=finance.refresh(self.file,self.config,self.fetch)
        self.assertEqual(counts,dict.fromkeys(self.sources,1))
        a,b,c,d=[j for m,j in self.requests]
        self.assertEqual((a['countDim'],b['countDim'],a['companyIds']),(4,5,self.company))
        self.assertEqual((c['unitType'],c['billSource'],c['fcCode'],c['startBillDate']),
                         ('2','11,22','CNY',self.sources['payable']['start']))
        self.assertEqual((d['startCreateDate'],d['companyId']),(self.sources['sales']['start'],self.company))
        for kind in self.sources:
            view=self.read(kind,source='jackyun',view='finance')
            self.assertEqual((view['state'],view['total']),('ready',1))
            self.assertEqual(set(view['available_kinds']),set(self.sources))
            self.assertEqual(set(view['rows'][0]),finance.FIELDS)
        a,b,c,d=[self.read(k)['rows'][0] for k in self.sources]
        self.assertEqual((a['amount_cents'],b['available_cents'],a['date']),(-123,0,'2026-01'))
        self.assertEqual((c['income_cents'],c['outgo_cents'],c['amount_cents']),(1000,20,None))
        self.assertEqual((c['status'],c['writeoff']),('已审核','部分核销'))
        self.assertEqual((d['amount_cents'],d['status'],d['date']),(1234,None,self.sales['billDate']))
        self.assertEqual(self.read('sales',q='ｘｓ０１')['total'],1)
        self.assertEqual(self.read('payable',q='XS01')['total'],0)
        self.assertNotIn('omit_this',self.file.read_text())
        self.assertNotIn(self.company,self.file.read_text())
        self.now.return_value+=dt.timedelta(hours=25)
        self.assertEqual(self.read('sales')['state'],'stale')

    def test_cli_payload(self):
        import subprocess

        def make_proc(returncode=0, stdout=b"", stderr=b""):
            return subprocess.CompletedProcess(
                args=["fin-fbs.unitbalance.get"],
                returncode=returncode,
                stdout=stdout,
                stderr=stderr,
            )

        self.assertTrue(issubclass(finance.UpstreamNullError, OSError))

        # Success with numeric 200 and Decimal float parsing
        ok_num = finance._cli_payload(
            make_proc(0, b'{"code": 200, "result": {"balance": 123.45, "count": 2}}')
        )
        self.assertEqual(ok_num["result"]["balance"], Decimal("123.45"))
        self.assertIsInstance(ok_num["result"]["balance"], Decimal)

        # Success with string "200"
        ok_str = finance._cli_payload(
            make_proc(0, b'{"code": "200", "result": {"balance": 0.10}}')
        )
        self.assertEqual(ok_str["result"]["balance"], Decimal("0.10"))
        self.assertIsInstance(ok_str["result"]["balance"], Decimal)

        # Invalid JSON / non-dict / NaN / oversize success raise ValueError without leaking raw data
        with self.assertRaises(ValueError) as ctx:
            finance._cli_payload(make_proc(0, b"{secret-token-invalid"))
        self.assertNotIn("secret-token-invalid", str(ctx.exception))
        self.assertIsNone(ctx.exception.__cause__)
        self.assertIsNone(ctx.exception.__context__)

        with self.assertRaises(ValueError):
            finance._cli_payload(make_proc(0, b"[1, 2, 3]"))

        with self.assertRaises(ValueError):
            finance._cli_payload(make_proc(0, b'{"code": 200, "balance": NaN}'))

        with self.assertRaises(ValueError):
            finance._cli_payload(make_proc(0, b" " * 8_000_001))

        # UpstreamNullError on nonzero stderr, nonzero stdout, and rc=0 with code != 200
        null_err_json = json.dumps(
            {
                "code": 500,
                "subCode": "0030099009",
                "msg": "空指针异常！",
                "result": {"contextId": "ctx-secret-999"},
            },
            ensure_ascii=False,
        ).encode("utf-8")

        for proc in (
            make_proc(1, b"", null_err_json),
            make_proc(1, b"", b"Error: " + null_err_json + b"\nUsage: xxx"),
            make_proc(1, null_err_json, b""),
            make_proc(0, null_err_json, b""),
        ):
            with self.assertRaises(finance.UpstreamNullError) as ctx:
                finance._cli_payload(proc)
            msg = str(ctx.exception)
            self.assertNotIn("ctx-secret-999", msg)
            self.assertNotIn("0030099009", msg)
            self.assertNotIn("空指针", msg)

        for proc in [make_proc(1, b'omit_this',b'omit_this'), make_proc(1, b'', b' ' * 70_000 + null_err_json),
                     make_proc(1, b'', null_err_json.replace(b'0030099009',b'0030099001')),
                     make_proc(0, b'{"code":500,"msg":"omit_this"}')]:
            with self.assertRaises(OSError) as ctx:
                finance._cli_payload(proc)
            self.assertIs(type(ctx.exception), OSError)
            self.assertNotIn('omit_this', str(ctx.exception))

    def test_null_response_retains_previous_balance(self):
        scope=dict(companyId=self.company,payable='11,22',sales='18')
        finance.refresh_current(self.file,scope,self.fetch)
        original=self.read()
        def fail(method,query):
            if query.get('countDim')==4:
                raise finance.UpstreamNullError("omit_this")
            return self.fetch(method,query)
        self.now.return_value+=dt.timedelta(hours=3)
        finance.refresh_current(self.file,scope,fail)
        latest=self.read()
        self.assertEqual(latest['sync_error'],'upstream_null')
        self.assertEqual(latest['rows'],original['rows'])
        self.assertEqual(latest['observed_at'],original['observed_at'])
        self.assertNotEqual(latest['attempted_at'],latest['observed_at'])
        self.assertIsNone(self.read('supplier_balance')['sync_error'])
        self.assertNotIn("omit_this",self.file.read_text())

    def test_config_fails_before_fetch(self):
        for invalid in [{},{'companyId':0},{'companyId':None},{'sources':{}},{'sources':{'foo':{}}},
                        {'sources':{'sales':{'start':'2025-12','end':'2026-01'}}},
                        {'sources':{'sales':dict(self.sources['sales'],billSource='')}},
                        {'sources':{'sales':dict(self.sources['sales'],billSource='18',url='omit_this')}},
                        {'sources':{'payable':dict(self.sources['payable'],end='2026-02-02 00:00:00')}},
                        {'sources':{'customer_balance':dict(self.sources['customer_balance'],countDim=6)}}]:
            config=dict(self.config,**invalid) if invalid else {}
            fetch=Mock()
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                finance.collect(config,fetch)
            fetch.assert_not_called()

    def test_output_isolated_from_other_feeds(self):
        self.file.write_bytes(b'{"kind":"inventory"}')
        fetch=Mock()
        with self.assertRaises(ValueError):
            finance.refresh(self.file,self.config,fetch)
        fetch.assert_not_called()
        self.assertEqual(self.file.read_bytes(),b'{"kind":"inventory"}')
        another=self.file.with_suffix('.other')
        finance.refresh(another,self.config,self.fetch)
        finance.refresh(another,self.config,self.fetch)
        self.assertEqual(finance.read(another,dict(kind='payable'))['total'],1)

    def test_reject_wrong_identity_currency_precision_scope_without_replacing(self):
        finance.refresh(self.file,self.config,self.fetch)
        previous=self.file.read_bytes()
        for kind,row,changes in [
            ('customer_balance',self.balance,dict(companyId='3')),
            ('supplier_balance',self.balance,dict(countDim=4)),
            ('supplier_balance',self.balance,dict(availableBalance='2.555')),
            ('customer_balance',self.balance,dict(unitType=4)),
            ('payable',self.payable,dict(unitType=1)),
            ('payable',self.payable,dict(paymentDetailList=[{'fcName':'美元'}])),
            ('payable',self.payable,dict(billType=140)),
            ('payable',self.payable,dict(billSource='2')),
            ('payable',self.payable,dict(billDate='2026-01-01 23:59:59')),
            ('sales',self.sales,dict(createDate='2026-01-04 00:00:00')),
            ('sales',self.sales,dict(fcCode='USD')),
            ('sales',self.sales,dict(trValue=True)),
        ]:
            with self.subTest(kind=kind,fields=changes),self.assertRaises(ValueError):
                config=dict(self.config,sources={kind:self.sources[kind]})
                finance.refresh(self.file,config,lambda *_:payload([dict(row,**changes)]))
            self.assertEqual(self.file.read_bytes(),previous)
        with self.assertRaisesRegex(ValueError,'订阅') as err:
            finance.refresh(self.file,self.config,lambda *_:dict(code=403,msg='omit_this'))
        self.assertNotIn('omit_this',str(err.exception))
        self.assertEqual(self.file.read_bytes(),previous)

    def test_sources_paging_dedup_and_limits(self):
        config=dict(self.config,sources={'supplier_balance':self.sources['supplier_balance']})
        data=[dict(self.balance,unitId=str(i+1),unitName=f'单位{i:03d}') for i in range(51)]
        def page(method,query):
            off=query['pageIndex']*query['pageSize']
            return payload(dict(rows=data[off:off+50],pageInfo=dict(pageIndex=query['pageIndex'],offset=off,total=51)))
        finance.refresh(self.file,config,page)
        first=self.read('supplier_balance')
        self.assertEqual((first['total'],len(first['rows']),first['next_offset']),(51,50,50))
        self.assertEqual(self.read('supplier_balance',offset='50')['rows'][0]['unit'],'单位050')
        self.assertEqual(self.read()['available_kinds'],['supplier_balance'])
        self.assertEqual(self.read()['state'],'unconfigured')
        for bad in [payload([self.balance,self.balance]),payload([self.balance],total=2),
                    payload(self.balance),payload(None),payload(dict(rows=data[:50],total=5000))]:
            with self.assertRaises(ValueError):
                finance.refresh(self.file,config,lambda *_:bad)
        with patch.object(finance,'MAX_CALLS',1),self.assertRaises(ValueError):
            finance.refresh(self.file,config,page)
        self.assertEqual(self.read('supplier_balance')['total'],51)

    def test_smaller_page_without_total_must_reach_empty_page(self):
        config=dict(self.config,sources={'supplier_balance':self.sources['supplier_balance']})
        data=[dict(self.balance,unitId=str(i+1)) for i in range(45)]
        requests=[]
        def fetch(method,query):
            index=query['pageIndex']
            requests.append((index,query['pageSize']))
            start=index*20
            return payload(dict(rows=data[start:start+20],pageInfo=dict(pageSize=20,pageIndex=index,offset=start)))
        finance.refresh(self.file,config,fetch)
        self.assertEqual(requests,[(0,50),(1,20),(2,20),(3,20)])
        self.assertEqual(self.read('supplier_balance')['total'],45)
        # A single short page without any paging fields also needs an empty page.
        fetch=Mock(side_effect=[payload([self.balance]),payload([])])
        finance.refresh(self.file,config,fetch)
        self.assertEqual(fetch.call_count,2)
        self.assertEqual(self.read('supplier_balance')['total'],1)

    def test_per_document_paging_metadata_supplies_full_count(self):
        config=dict(self.config,sources={'payable':self.sources['payable']})
        requests=[]
        def fetch(method,query):
            index=query['pageIndex']
            requests.append(index)
            start=index*20
            info=dict(pageSize=20,total=81,pageIndex=index,offset=start)
            return payload([dict(self.payable,id=str(i+1),billNum=f'YF{i+1}',pageInfo=info)
                            for i in range(start,min(start+20,81))])
        finance.refresh(self.file,config,fetch)
        self.assertEqual(requests,[0,1,2,3,4])
        self.assertEqual(self.read('payable')['total'],81)
        self.assertEqual(len(self.read('payable',offset=50)['rows']),31)

    def test_conflicting_paging_metadata_or_unproven_end_preserves_prior(self):
        config=dict(self.config,sources={'customer_balance':self.sources['customer_balance']})
        finance.refresh(self.file,config,self.fetch)
        before=self.file.read_bytes()
        another=dict(self.balance,unitId='888')
        first=payload([self.balance],pageInfo=dict(pageSize=1,total=2))
        cases=[
            [payload([self.balance],pageInfo=dict(pageSize=0))],
            [payload([self.balance],pageIndex=False)],
            [payload([self.balance],offset=1)],
            [payload([self.balance],pageInfo=dict(pageSize=1),pageSize=50)],
            [payload([dict(self.balance,pageInfo={'total':81})],total=1)],
            [payload([dict(self.balance,pageInfo={'total':1}),dict(another,pageInfo={'total':2})])],
            [first,payload([],pageInfo=dict(pageSize=1,total=2))],
            [first,payload([another],pageInfo=dict(pageSize=1,total=3))],
            [first,payload([another],pageInfo=dict(pageSize=1,total=2,offset=2))],
            [first,payload([another],pageInfo=dict(pageSize=2,total=2))],
            [payload([self.balance]),payload([another])],
            [payload([self.balance]),dict(code=403)],
        ]
        for i,replies in enumerate(cases):
            with self.subTest(case=i),self.assertRaises(ValueError):
                finance.refresh(self.file,config,Mock(side_effect=replies))
            self.assertEqual(self.file.read_bytes(),before)
        with patch.object(finance,'MAX_CALLS',1), self.assertRaises(ValueError):
            finance.refresh(self.file,config,lambda *_:payload([self.balance]))
        self.assertEqual(self.file.read_bytes(),before)

    def test_month_live_partial_recovery_and_scope(self):
        settings=dict(companyId=self.company,payable='2,11,22',sales='18')
        def fetch(method,query):
            if method.endswith('unitbalance.get'):
                raise OSError('upstream private')
            if method.endswith('listreceivablespay'):
                return payload([],pageInfo={'total':0,'offset':0,'pageIndex':0,'pageSize':50})
            return self.fetch(method,query)
        first=finance.refresh_current(self.file,settings,fetch)
        self.assertEqual((first['payable'],first['sales']),(1,0))
        self.assertEqual(self.read('payable')['bill_source'],'2,11,22')
        self.assertEqual(self.read('sales')['total'],0)
        self.assertEqual(self.read()['sync_error'],'upstream')
        self.assertIsNone(self.read()['total'])
        self.assertEqual(set(self.read()['failed_kinds']),set(finance.DIMENSIONS))
        self.assertNotIn('private',self.file.read_text())
        self.assertNotIn(self.company,json.dumps(self.read('payable')))
        with patch.object(finance,'_now',return_value=dt.datetime(2026,2,1,12)):
            def recover(method,query):
                if method.endswith('unitbalance.get'):
                    return self.fetch(method,query)
                return payload([{'invalid':1}])
            finance.refresh_current(self.file,settings,recover)
            previous=self.read('payable')
            self.assertEqual(previous['state'],'stale')
            self.assertEqual(previous['sync_error'],'validation')
            self.assertEqual(previous['observed_at'],'2026-01-05 01:00:00')
            self.assertEqual(previous['attempted_at'],'2026-02-01 12:00:00')
            self.assertEqual(previous['rows'][0]['bill_no'],'YF01')
            self.assertEqual(self.read()['end'],'2026-02')
            self.assertEqual(self.read()['state'],'ready')
            self.assertIsNone(self.read()['sync_error'])
            self.assertEqual(len(self.read()['available_kinds']),4)
            with self.assertRaises(ValueError):
                finance.refresh_current(self.file,dict(settings,companyId='3'),fetch)

    def test_month_live_block_corrupt_cache_or_changed_sources(self):
        scope=dict(companyId=self.company,payable='2,11,22',sales='18')
        with self.assertRaises(ValueError):
            finance.refresh_current(self.file,dict(scope,sales='18,2'),self.fetch)
        finance.refresh_current(self.file,scope,Mock(side_effect=OSError('private')))
        self.assertEqual(len(self.read()['failed_kinds']),4)
        self.assertEqual(self.read()['state'],'error')
        with self.assertRaises(ValueError):
            finance.refresh_current(self.file,dict(scope,payable='18'),self.fetch)
        finance.refresh_current(self.file,scope,self.fetch)
        self.assertEqual(self.read('sales')['total'],1)
        doc=json.loads(self.file.read_text())
        doc['sources']['payable']['rows'][0]['tel']='private'
        self.file.write_text(json.dumps(doc))
        self.assertEqual(self.read('sales')['state'],'error')
        self.assertNotIn('private',json.dumps(self.read('payable')))

    def test_unavailable_empty_corrupt_and_malicious_views(self):
        self.assertEqual(self.read()['state'],'unconfigured')
        self.assertIsNone(self.read()['total'])
        finance.refresh(self.file,self.config,lambda *_:payload([]))
        self.assertEqual((self.read()['state'],self.read()['total']),('ready',0))
        for extra in [dict(offset=True),dict(offset='-1'),dict(offset='1.5'),dict(q='\n'),dict(q='x'*101),
                      dict(kind='ad'),dict(kind=[]),dict(path='x'),dict(source='erp'),dict(view='other')]:
            with self.assertRaises(ValueError):
                self.read(**extra)
        doc=json.loads(self.file.read_text())
        mutated=deepcopy(doc)
        mutated['sources']['sales']['rows']=[{'name':'omit_this'}]
        for raw in [b'{',json.dumps(mutated).encode(),b'x'*(finance.MAX_BYTES+1)]:
            self.file.write_bytes(raw)
            out=self.read()
            self.assertEqual((out['state'],out['available_kinds'],out['rows'],out['total']),('error',[],[],None))


if __name__=='__main__':
    unittest.main()
