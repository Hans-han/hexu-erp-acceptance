import test from 'node:test'
import {financeSyncNotice} from '../../static/finance-evidence.js'
import assert from 'node:assert/strict'
import {completedSales,evidencePage,evidenceStatus,evidenceURL,ledgerRows,pullPlanSummary,selectFunds,sumCents,validatedDetail} from '../src/liveFinance.js'

const row={company:'测试公司',unit:'甲',date:'2026-12-11 00:00:00',bill_no:'NO.1',amount_cents:null}
const source={state:'ready',kind:'sales',start:'2026-12-01 00:00:00',end:'2026-12-15 11:12:13',
  observed_at:'2026-12-15 11:12:13',rows:[row],total:2,offset:0,limit:1,next_offset:1}

test('财务状态按接口分开，保留异常码与最近尝试时间，关键词匹配数不作同名客户总数',()=>{
  const failure={...source,sync_error:'upstream_null',attempted_at:'2026-12-16 08:35:00'}
  const interrupted=evidenceStatus(failure)
  assert.match(interrupted.label,/0030099009.*保留历史/)
  assert.equal(interrupted.stamp,failure.attempted_at)
  assert.equal(evidenceStatus({...failure,attempted_at:null}).stamp,'')
  assert.doesNotMatch(evidenceStatus({state:'error',sync_error:'secret'}).label,/secret/)
  assert.equal(evidenceStatus({state:'error',sync_error:'pending'}).label,'待续采')
  assert.equal(evidenceStatus({state:'unconfigured'}).label,'尚未接入')
  assert.equal(evidenceStatus({...source,state:'stale'}).label,'历史数据')
  assert.equal(evidenceStatus({...source,total:0}).label,'本期无记录')
  assert.equal(evidenceStatus({...source,total:0},true).label,'无匹配')
  assert.equal(evidenceStatus(source,false,true).label,'已同步')
  assert.equal(evidenceStatus(source).label,'2 条')
})

test('采集计划只使用受校验的后端时间，区分到期、延迟、没有剩余计划和未配置',()=>{
  const plan={times:['08:35','14:35','20:35'],until:'2026-12-27 23:59:59',next_at:'2026-12-16 20:35:00',expired:false,overdue:false}
  assert.equal(pullPlanSummary(plan).label,'下次计划 2026-12-16 20:35')
  assert.match(pullPlanSummary({...plan,expired:true}).label,/采集已到期/)
  assert.match(pullPlanSummary({...plan,overdue:true}).label,/采集延迟/)
  assert.match(pullPlanSummary({...plan,next_at:null}).label,/无剩余计划/)
  for (const value of [null,{...plan,times:['24:70']},{...plan,next_at:'invalid'},{...plan,next_at:'2027-01-01 08:35:00'}])
    assert.equal(pullPlanSummary(value),null)
})

test('销售参考只用独立订单汇总，已完成销售额缺项不补零，拒绝错误总计',()=>{
  const sales={...source,source:'jackyun',summary:{orders:4,lines:5},completed:{orders:2,lines:3,sale_cents:0,unknown_sales:0}}
  assert.equal(completedSales(sales).completed.sale_cents,0)
  const missing={...sales,completed:{...sales.completed,unknown_sales:1,sale_cents:null}}
  assert.equal(completedSales(missing).completed.sale_cents,null)
  for (const patch of [{sale_cents:null},{unknown_sales:1},{orders:6},{lines:6},{lines:0}]){
    assert.throws(()=>completedSales({...sales,completed:{...sales.completed,...patch}}))
  }
  assert.throws(()=>completedSales({...sales,source:'other'}))
  assert.throws(()=>completedSales({...sales,summary:null}))
})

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

test('同名客户必须先在服务端精确过滤，拒绝旧版本返回、错户及总数不一致',()=>{
  const url=new URL(evidenceURL('sales',' NO.1 ',0,'甲&乙'),'https://example.invalid')
  assert.equal(url.searchParams.get('exact_unit'),'甲&乙')
  assert.equal(url.searchParams.get('q'),'NO.1')
  const scoped={...source,exact_unit:'甲',source_total:51}
  assert.equal(evidencePage(scoped,'sales',0,'甲').total,2)
  for(const response of [source,{...scoped,exact_unit:'甲一'},{...scoped,rows:[{...row,unit:'甲一'}]},
    {...scoped,source_total:1},{...scoped,source_total:undefined}]){
    assert.throws(()=>evidencePage(response,'sales',0,'甲'))
  }
  assert.throws(()=>evidencePage(scoped,'sales'))
  assert.equal(evidenceStatus({...scoped,total:0,source_total:0},true,true).label,'本期无记录')
  assert.equal(evidenceStatus({...scoped,total:0},true,true).label,'无匹配')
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
