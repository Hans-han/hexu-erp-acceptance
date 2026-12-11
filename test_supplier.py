import base64
import csv
from copy import deepcopy
import io
import sqlite3
import unittest
from zipfile import ZipFile

import supplier
import supplier_sync as sync
import trade


def bill(no='AP01',value='100',order='native-1',**change):
    return dict(dict(brand='品牌甲',bill=no,kind='财务应付',status='有效',revision=1,bill_on='2026-04-01',
        effective_on='2026-04-01',amount=value,lines=[dict(line_id='L1',order_source=order,sku='A',line_amount=value)]),**change)


def csvfile(*docs):
    stream=io.StringIO()
    writer=csv.writer(stream)
    keys=supplier.HEAD+supplier.LINE
    writer.writerow([supplier.LABEL[k] for k in keys])
    for d in docs:
        for l in d['lines']:
            writer.writerow([dict(d,**l).get(k,'') for k in keys])
    return stream.getvalue()


class ReconciliationTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        trade.init(self.db)
        supplier.init(self.db)
        self.g=dict(code='G1',name='茶叶团',client='团长',brand='品牌甲',starts_on='2026-04-01',ends_on='2026-04-10',mechanism='包邮',
                    items=[dict(sku='A',name='茶',warehouse='品牌仓',kind='代发',retail_cents=9000,supply_cents=7000,cost_cents=5000)])
        trade.create_group(self.db,self.g)
        self.o=dict(source_id='native-1',order_no='DX-01',line_no='1',group_code='G1',sku='A',ordered_on='2026-04-01',qty=2,retail_cents=9000)
        self.oid=trade.enter_order(self.db,self.o)['id']

    def get(self,path,**q):
        return supplier.api(self.db,'GET',path,{},q)

    def test_partial_credit_cutoff_and_payments(self):
        d=self.db
        for b in [bill('HALF1','50'),bill('HALF2','50')]:
            supplier.put_doc(d,b,'测试')
        signed=bill('CREDIT','-50',bill_on='2026-04-02',effective_on='2026-04-02')
        supplier.put_doc(d,signed,'测试')
        trade.enter_refund(d,dict(source_id='REF',order_id=self.oid,occurred_on='2026-04-02',qty=1))
        trade.enter_payment(d,dict(ref='PAID',order_id=self.oid,paid_on='2026-04-03',amount=2600,side='ap'))
        for day,ap,paid,records in [('2026-04-01',10000,0,2),('2026-04-02',5000,0,3),('2026-04-03',5000,2600,3)]:
            r=self.get('/overview',as_of=day)
            b=r['summary'][0]
            self.assertEqual((b['source'],b['accrued'],b['paid'],b['difference'],b['outstanding']),(ap,ap,paid,0,ap-paid))
            self.assertIsNone(b['unpaid'])
            o=self.get('/order',id=self.oid,as_of=day)
            self.assertEqual(len(o['sources']),records)
            self.assertEqual(o['order']['state'],'一致')
        self.assertEqual(self.get('/order',id=self.oid)['payments'][0]['ref'],'PAID')

    def test_complete_replacement_void_and_repeat(self):
        d=self.db
        v1=bill(lines=[dict(line_id='a',order_source='native-1',line_amount='80'),dict(line_id='b',line_amount='20')])
        self.assertEqual(supplier.import_csv(d,'documents',csvfile(v1))['count'],1)
        self.assertEqual(supplier.import_csv(d,'documents',csvfile(v1))['duplicate'],1)
        before=self.get('/overview',as_of='2026-04-01')
        self.assertEqual(before['orders'][0]['delta'],-2000)
        self.assertEqual(before['summary'][0]['unlinked'],2000)
        v2=bill(revision=2,effective_on='2026-04-02',unpaid='99')
        v3=dict(v2,revision=3,effective_on='2026-04-03',status='作废')
        # Import newest first, then a delayed intermediate revision.
        supplier.import_csv(d,'documents',csvfile(v3,v2))
        self.assertEqual(self.get('/overview',as_of='2026-04-01')['summary'][0]['unlinked_count'],1)
        mid=self.get('/overview',as_of='2026-04-02')
        self.assertEqual((mid['orders'][0]['delta'],mid['summary'][0]['unpaid']),(0,9900))
        after=self.get('/overview',as_of='2026-04-03')
        self.assertEqual((after['bills'][0]['status'],after['orders'][0]['state'],after['summary'][0]['source']),('作废','缺原单',0))
        history=self.get('/bill',id=before['bills'][0]['id'])
        self.assertEqual((len(history['history']),len(history['lines']),history['active']),(3,2,False))

    def test_atomic_conflicts_ambiguous_and_manual_binding(self):
        self.db.commit()
        supplier.put_doc(self.db,bill(),'测试')
        with self.assertRaises(ValueError):
            supplier.import_csv(self.db,'documents',csvfile(bill('NEW'),bill(value='200')))
        self.assertEqual(self.db.execute('SELECT count(*) FROM sp_docs').fetchone()[0],1)
        with self.assertRaises(ValueError):
            supplier.import_csv(self.db,'documents',csvfile(bill('NEW',kind='采购结算')))
        other=trade.create_group(self.db,dict(self.g,code='G2',brand='品牌乙'))
        otherid=trade.enter_order(self.db,dict(self.o,group_code='G2',source_id='other'))['id']
        unknown=bill('UNKNOWN',order='invalid')
        supplier.import_csv(self.db,'documents',csvfile(unknown))
        l=self.get('/overview')['unmatched'][0]
        ref=dict(doc_id=l['doc_id'],line_id='L1',order_id=otherid,note='品牌确认证明')
        with self.assertRaises(ValueError):
            supplier.link(self.db,ref)
        supplier.link(self.db,dict(ref,order_id=self.oid))
        self.assertFalse(self.get('/overview')['unmatched'])
        self.assertEqual(self.get('/bill',id=l['doc_id'])['lines'][0]['match'],'人工关联')
        self.assertEqual(self.get('/overview',brand='品牌乙')['summary'][0]['source'],0)

    def test_balance_date_export_and_bad_csv(self):
        before='2026-04-01'
        common=dict(brand='品牌甲',as_of=before,revision=1,balance='120.50')
        self.assertEqual(supplier.put_balance(self.db,common,'快照'),1)
        self.assertEqual(supplier.put_balance(self.db,common,'快照'),0)
        with self.assertRaises(ValueError):
            supplier.put_balance(self.db,dict(common,balance='121'),'快照')
        new=self.get('/overview',as_of=before)['summary'][0]
        self.assertEqual((new['balance'],new['balance_difference']),(12050,2050))
        self.assertIsNone(self.get('/overview',as_of='2026-04-03')['summary'][0]['balance_difference'])
        data=self.get('/export',as_of=before)
        with ZipFile(io.BytesIO(base64.b64decode(data['base64']))) as f:
            sheet=f.read('xl/worksheets/sheet1.xml').decode()
            self.assertIn('品牌甲',sheet)
            self.assertIn('DX-01',sheet)
            self.assertIn('120.5',sheet)
        for wrong in [bill(value='1.001'),bill('B',amount='8'),bill(revision='0')]:
            with self.assertRaises(ValueError):
                supplier.import_csv(self.db,'documents',csvfile(wrong))


class NativeReadTest(unittest.TestCase):
    @staticmethod
    def config():
        # Synthetic responses exercise the explicit tenant mapping, not a production schema.
        return dict(tenant='T',sources=[dict(mode='balances',method=sync.BALANCE_METHOD,unit='yuan',brands={'1':'甲','2':'乙'},
          fields=dict(brand='vendor',as_of='date',balance='amount',revision='change'),currency={'fixed':'CNY'},scope={'side':['AP']},
          request=dict(end='cutoff',page='page',size='size',date_format='date'),response=dict(code='ok',success='1',total='total',records='rows'))])

    def test_native_fixed_balance_pagination_and_dry_run(self):
        reqs=[]
        def read(method,req):
            reqs.append((method,req))
            return {'ok':'1','total':2,'rows':[dict(vendor=str(req['page']),date='2026-04-01',side='AP',change=1,amount='24.50')]}
        rows=sync.collect(self.config(),'2026-04-01 00:00:00','2026-04-01 23:59:59',1,read)
        self.assertEqual(reqs[1],(sync.BALANCE_METHOD,{'cutoff':'2026-04-01','page':2,'size':1}))
        d=sqlite3.connect(':memory:')
        self.addCleanup(d.close)
        supplier.init(d)
        self.assertEqual(sync.import_window(d,rows,False)['new_versions'],2)
        self.assertEqual(d.execute('SELECT count(*) FROM sp_balances').fetchone()[0],0)
        sync.import_window(d,rows,True)
        self.assertEqual(sync.import_window(d,rows,True)['duplicates'],2)

    def test_balance_query_date_and_source_sign(self):
        c=self.config()
        s=c['sources'][0]
        s.update(as_of_source='requested_end',revision_source='requested_end',sign=-1)
        del s['fields']['as_of'],s['fields']['revision']
        batch=sync.collect(c,'2026-04-01 00:00:00','2026-04-01 10:00:00',10,
          lambda *_:{'ok':'1','total':1,'rows':[dict(vendor='1',amount='-50.25',side='AP')]})
        v=batch[0][-1]
        self.assertEqual((v['as_of'],v['revision'],v['balance']),('2026-04-01',20260401100000,5025))

    def test_document_contract_and_read_only_restrictions(self):
        c=self.config()
        s=c['sources'][0]
        s.update(mode='documents',method='fin.payable.query',official_doc='https://open.jackyun.com/example/test-only',
                 kind='财务应付',statuses={'ok':'有效','cancel':'作废'},line={'line_id':'id','line_amount':'net','order_no':'order','order_line':'line'},
                 fields=dict(brand='vendor',bill='no',revision='change',bill_on='booked',effective_on='effective',status='status',amount='net',lines='items',line_count='itemCount'))
        s['request']['start']='begin'
        rec={'vendor':'1','side':'AP','no':'YF-A','change':'2026-04-01 06:12:00','booked':'2026-04-01','effective':'2026-04-01',
             'status':'ok','net':'52','itemCount':1,'items':[dict(id='1',net='52',order='DX-01',line='1')]}
        read=lambda m,r:{'ok':'1','total':1,'rows':[rec]}
        params=('2026-04-01 00:00:00','2026-04-01 23:59:59',1,read)
        vals=sync.collect(c,*params)
        head,lines=supplier.normalize(vals[0][-1],vals[0][2])
        self.assertEqual((head['amount'],head['revision'],lines[0]['order_no']),(5200,20260401061200,'DX-01'))
        rec['itemCount']=2
        with self.assertRaisesRegex(ValueError,'完整'):
            sync.collect(c,*params)
        for m in ['erp.purch.get','fin.payable.create','fin-fbs.billinfo.receivepaymentlist','fin.payable.delete.get',sync.BALANCE_METHOD]:
            with self.assertRaises(ValueError):
                sync.validate_source(dict(s,method=m))

    def test_duplicate_pages_and_wrong_side_block_window(self):
        page=lambda side:{'ok':'1','total':2,'rows':[dict(vendor='1',date='2026-04-01',side=side,change=1,amount='30')]}
        for msg,res in [('重复',page('AP')),('范围',page('AR')),('分页',{'ok':'1','total':2,'rows':[]})]:
            with self.assertRaisesRegex(ValueError,msg):
                sync.collect(self.config(),'2026-04-01 00:00:00','2026-04-01 10:00:00',1,lambda *_:res)


if __name__=='__main__':
    unittest.main()
