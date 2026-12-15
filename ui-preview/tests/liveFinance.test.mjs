import test from 'node:test'
import {financeSyncNotice} from '../../static/finance-evidence.js'
import assert from 'node:assert/strict'
import {evidencePage,evidenceURL,ledgerRows,selectFunds,sumCents,validatedDetail} from '../src/liveFinance.js'

const row={company:'测试公司',unit:'甲',date:'2026-12-11 00:00:00',bill_no:'NO.1',amount_cents:null}
const source={state:'ready',kind:'sales',start:'2026-12-01 00:00:00',end:'2026-12-15 11:12:13',
  observed_at:'2026-12-15 11:12:13',rows:[row],total:2,offset:0,limit:1,next_offset:1}

test('财务四类记录固定同源查询并编码搜索值，拒绝未知类型、负分页和过长输入',()=>{
  for (const kind of ['sales','payable','customer_balance','supplier_balance']){
    const url = new URL(evidenceURL(kind,' 甲&kind=bad ',100),'https://example.invalid')
    assert.equal(url.pathname,'/api/trade/orders')
    assert.deepEqual(Object.fromEntries(url.searchParams),{source:'jackyun',view:'finance',kind,q:'甲&kind=bad',offset:'100'})
  }
  assert.throws(()=>evidenceURL('all'))
  assert.throws(()=>evidenceURL('sales','',-1))
  assert.throws(()=>evidenceURL('sales','a'.repeat(101)))
})

test('吉客云历史、失败、未配置与成功空表不混淆，未知金额不补零',()=>{
  for (const state of ['error','unconfigured']) {
    assert.deepEqual(evidencePage({state,kind:'sales'},'sales'),{state,kind:'sales'})
  }
  assert.equal(evidencePage({...source,state:'stale',sync_error:'upstream'},'sales').state,'stale')
  assert.equal(evidencePage({...source,rows:[],total:0,next_offset:null},'sales').total,0)
  assert.equal(evidencePage(source,'sales').rows[0].amount_cents,null)
  assert.equal(evidencePage({...source,kind:'supplier_balance',rows:[{...row,bill_no:null,available_cents:0}]},'supplier_balance').rows[0].available_cents,0)
  assert.throws(()=>evidencePage({...source,rows:[{...row,amount_cents:''}]},'sales'))
})

test('分页偏移、来源种类、单号及记录数均须一致，避免旧请求串页',()=>{
  assert.equal(evidencePage({...source,offset:1,next_offset:null},'sales',1).offset,1)
  for (const malformed of [{kind:'payable'},{offset:1},{next_offset:null},{rows:[]},{rows:[{...row,bill_no:null}]}]) {
    assert.throws(()=>evidencePage({...source,...malformed},'sales'))
  }
})

test('应收台账以完整单位名称为范围，区分负余额、零余额和无匹配',()=>{
  const rows=[{party:'甲',groups:1,total:1000,paid:300,balance:700},
    {party:'甲一',groups:1,total:100,paid:200,balance:-100},
    {party:'ZZ',groups:2,total:10,paid:10,balance:0}]
  assert.deepEqual(ledgerRows(rows,'甲'),[rows[0]])
  assert.deepEqual(ledgerRows(rows,'','甲','credit'),[rows[1]])
  assert.deepEqual(ledgerRows(rows,'','zz','closed'),[rows[2]])
  assert.deepEqual(ledgerRows(rows,'乙'),[])
  assert.equal(ledgerRows(rows,'','','open').length,2)
  assert.throws(()=>ledgerRows([{...rows[0],paid:null}]))
  assert.throws(()=>ledgerRows([{...rows[0],balance:701}]))
  assert.equal(sumCents(rows,'balance'),600)
  assert.equal(sumCents([rows[2]],'balance'),0)
  assert.equal(sumCents([],'balance'),null)
  assert.equal(sumCents([{a:1},{a:null}],'a'),null)
  assert.equal(sumCents([{a:Number.MAX_SAFE_INTEGER},{a:1}],'a'),null)
})

test('核对只按真实当前订单行应收或应付字段计算，不允许两个方向混用',()=>{
  const item={total:400,paid:100,balance:300}
  const ar={...item,rows:[{ar_cents:250,received_cents:90},{ar_cents:150,received_cents:10}]}
  const ap={...item,rows:[{ap_cents:400,paid_cents:100}]}
  assert.equal(validatedDetail(ar,'ar').balance,300)
  assert.equal(validatedDetail(ap,'ap').balance,300)
  assert.throws(()=>validatedDetail(ar,'ap'))
  assert.throws(()=>validatedDetail({...ap,total:300},'ap'))
})

test('垫款、预存、授信保留各自截止日与客户限制，拒绝串期与本金不平',()=>{
  const day='2026-12-15'
  const advance={client:'甲',date:day,amount:200,paid:80,remaining:120,ref:'REF1'}
  const data={date:day,rows:[advance,{...advance,client:'甲乙',ref:'REF2'}]}
  assert.deepEqual(selectFunds(data,'advances',day,'甲','ref1'),[advance])
  assert.deepEqual(selectFunds(data,'advances',day,'乙'),[])
  assert.throws(()=>selectFunds(data,'advances','2026-12-14'))
  assert.throws(()=>selectFunds({date:day,rows:[{...advance,remaining:199}]},'advances',day))
  assert.throws(()=>selectFunds({rows:[{client:'甲',received_on:'2026-12-16'}]},'deposits',day))
  assert.deepEqual(selectFunds({date:day,rows:[{client:'甲',limit_cents:null,advances:[]}]},'credit',day),[])
  const credit={client:'甲',limit_cents:0,effective_on:day}
  assert.deepEqual(selectFunds({date:day,rows:[credit]},'credit',day),[credit])
})

test('失败时间与上次快照时间分开，错误文案不透传接口内容',()=>{
  const error={state:'error',sync_error:'upstream_null',attempted_at:'2026-12-15 11:12:13'}
  const msg=financeSyncNotice(error)
  assert.match(msg,/11:12:13/)
  assert.match(msg,/0030099009/)
  assert.match(msg,/不能据此认定欠款为零/)
  assert.equal(financeSyncNotice(source),'')
  for(const state of ['ready','stale']){
    const snapshot=financeSyncNotice({...error,state,observed_at:'2026-12-15 09:12:13'})
    assert.match(snapshot,/上次成功同步/)
    assert.doesNotMatch(snapshot,/暂无可核对/)
  }
  assert.doesNotMatch(financeSyncNotice({state:'error',sync_error:'omit_this',attempted_at:'omit_this'}),/omit_this/)
})
