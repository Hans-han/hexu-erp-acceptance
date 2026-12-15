import assert from 'node:assert/strict'
import test from 'node:test'
import {createPlanner} from '../src/stockPlan.js'

const stock = [
  {sku:'HX-2604',available:52,warehouses:[{name:'杭州一仓',available:38},{name:'宁波二仓',available:14}]},
  {sku:'HX-2606',available:0,warehouses:[{name:'杭州一仓',available:0}]}
]
const line = (qty,wh='杭州一仓',sku='HX-2604')=>({sku,wh,qty})
const plan = (planner,title,lines,date='2026-12-15')=>({...planner.create(date),company:"山野研究所",title,lines})

test('同仓同商品累计跨日跨客户草稿，排除本人、异仓和其他货号',()=>{
  const p=createPlanner(stock)
  const a=plan(p,'甲团',[line(15)])
  const b=plan(p,'乙团',[line(12),line(4,'宁波二仓')])
  const c=plan(p,'丙团',[line(14)])
  const d=plan(p,'次日团',[line(38)],'2026-12-16')
  d.company="有间好物"
  const e=plan(p,'异货团',[line(1,'杭州一仓','HX-2606')])
  for(const draft of [a,b,c,d,e])assert.ok(p.submit(draft).row)
  assert.deepEqual(p.snapshot().map(o=>o.warehouses.map(w=>w.available)),[[38,14],[0]])
  assert.equal(p.snapshot()[0].demand,83)
  assert.deepEqual(p.snapshot()[0].warehouses.map(w=>w.demand),[79,4])
  const [check,otherWarehouse]=p.review(b)
  assert.equal(check.total,79)
  assert.equal(check.overBy,41)
  assert.deepEqual(check.others.map(r=>r.title),['甲团','丙团','次日团'])
  assert.equal(otherWarehouse.total,4)
  assert.equal(otherWarehouse.overBy,0)
  assert.equal(p.review(d)[0].total,79)
  const adjusted={...b,lines:[line(9)]}
  assert.equal(p.review(adjusted)[0].overBy,38)
  p.submit(adjusted)
  assert.equal(p.list().length,5)
  assert.equal(p.review(c)[0].total,76)
})

test('确认时按最新可用量整单复核，过期草稿不部分扣减，减量可重试',()=>{
  const p=createPlanner(stock)
  const a=plan(p,'先锁',[line(30)])
  const b=plan(p,'后锁',[line(6,'宁波二仓'),line(20)])
  p.submit(a)
  p.submit(b)
  assert.equal(p.review(b)[1].overBy,12)
  assert.equal(p.review(b)[1].shortBy,0)
  assert.equal(p.submit(a,true).row.locked,true)
  const current=p.snapshot()
  assert.equal(current[0].available,22)
  assert.equal(current[0].warehouses[0].available,8)
  assert.equal(p.review(b)[1].shortBy,12)
  assert.equal(p.review(b)[1].holders[0].title,'先锁')
  assert.match(p.submit(b,true).error,/整团未锁定/)
  assert.deepEqual(p.snapshot(),current)
  assert.equal(p.list().find(row=>row.id===b.id).locked,false)
  const adjusted={...b,lines:[line(6,'宁波二仓'),line(8)]}
  assert.ok(p.submit(adjusted,true).row)
  assert.equal(p.snapshot()[0].available,8)
  assert.deepEqual(p.snapshot()[0].warehouses.map(w=>w.available),[0,8])
})

test('多行相同货号和仓库不能绕过库存限制，重复确认和回写均被拒绝',()=>{
  const p=createPlanner(stock)
  const a=plan(p,'分行',[line(30),line(10)])
  assert.match(p.submit(a,true).error,/不足/)
  assert.deepEqual(p.snapshot().map(o=>o.warehouses.map(w=>w.available)),[[38,14],[0]])
  a.lines[1].qty=8
  const {row}=p.submit(a,true)
  assert.deepEqual(row.lines,[line(38)])
  assert.match(p.submit(a,true).error,/重复/)
  assert.match(p.submit({...a,lines:[]}).error,/重复/)
  assert.equal(p.snapshot()[0].available,14)
  assert.equal(p.review(plan(p,'次日',[line(1)],'2026-12-16'))[0].shortBy,1)
  p.reset()
  assert.deepEqual(p.snapshot().map(o=>o.warehouses.map(w=>w.available)),[[38,14],[0]])
  assert.deepEqual(p.list(),[])
})

test('允许空排期，拒绝无商品确认、未知仓库、无效件数、日期和缺货商品',()=>{
  const p=createPlanner(stock)
  const empty=plan(p,'待排期',[])
  assert.ok(p.submit(empty).row)
  assert.match(p.submit(empty,true).error,/添加商品/)
  for (const item of [line(1,'无此仓'),line(1,'杭州一仓','无此货'),line(1,'杭州一仓','HX-2606'),
    line(-1),line(0),line(''),line(1.2),line(Infinity),line(NaN),line(Number.MAX_SAFE_INTEGER+1)]) {
    assert.ok(p.submit(plan(p,'异常订单',[item]),true).error)
  }
  assert.ok(p.submit(plan(p,'异常日期',[line(1)],'2026-02-30'),true).error)
  assert.ok(p.submit(plan(p,' ',[line(1)]),true).error)
  assert.deepEqual(p.snapshot().map(o=>o.warehouses.map(w=>w.available)),[[38,14],[0]])
})

test('提交和查询均不共享外部可变数据，模拟锁定不修改商品档案',()=>{
  const p=createPlanner(stock)
  const raw=plan(p,'已锁',[line(10)])
  p.submit(raw,true)
  raw.lines[0].qty=30
  p.snapshot()[0].warehouses[0].available=999
  p.list().splice(0)
  assert.equal(p.snapshot()[0].warehouses[0].available,28)
  assert.equal(stock[0].warehouses[0].available,38)
})

test('缺口 7 件转至另一仓，合并已有计划，不自动保存或锁定',()=>{
  const p=createPlanner(stock)
  p.submit(plan(p,'先锁',[line(30)]),true)
  const draft=plan(p,'本团',[line(15),line(7,'宁波二仓')])
  p.submit(draft)
  const move=p.transfer(draft,draft.lines[0])
  assert.equal(move.wh,'宁波二仓')
  assert.equal(move.qty,7)
  assert.deepEqual(move.lines,[line(8),line(14,'宁波二仓')])
  assert.deepEqual(p.list().find(r=>r.id===draft.id).lines,draft.lines)
  assert.equal(p.snapshot()[0].available,22)
  assert.equal(p.transfer({...draft,lines:move.lines},draft.lines[0]),null)
  const confirmed=p.submit({...draft,lines:move.lines},true)
  assert.ok(confirmed.row)
  assert.equal(p.snapshot()[0].available,0)
  assert.equal(p.transfer(draft,draft.lines[0]),null)
})

test('整行转仓并移除空行，保留其他商品和整团总数',()=>{
  const p=createPlanner([...stock,{sku:'HX-2601',available:100,warehouses:[{name:'杭州一仓',available:100}]}])
  p.submit(plan(p,'先锁',[line(38)]),true)
  const other=line(15,'杭州一仓','HX-2601')
  const draft=plan(p,'本团',[line(7),other])
  const move=p.transfer(draft,draft.lines[0])
  assert.deepEqual(move.lines,[other,line(7,'宁波二仓')])
  assert.deepEqual(p.snapshot()[0].warehouses.map(w=>w.available),[0,14])
  assert.ok(p.submit({...draft,lines:move.lines},true).row)
  assert.equal(p.snapshot()[0].available,7)
})

test('仅草稿累计超量、同一货号另一仓不足或含现有行后不足时均不建议调仓',()=>{
  const p=createPlanner(stock)
  p.submit(plan(p,'草稿',[line(30)]))
  const draft=plan(p,'本团',[line(15),line(8,'宁波二仓')])
  assert.equal(p.review(draft)[0].overBy,7)
  assert.equal(p.transfer(draft,draft.lines[0]),null)
  p.submit(plan(p,'先锁',[line(30)]),true)
  assert.equal(p.transfer(draft,draft.lines[0]),null)
  p.submit(plan(p,'占用二仓',[line(8,'宁波二仓')]),true)
  assert.equal(p.transfer({...draft,lines:[line(15)]},draft.lines[0]),null)
  assert.equal(p.transfer(plan(p,'缺货',[line(1,'杭州一仓','HX-2606')]),line(1,'杭州一仓','HX-2606')),null)
})

test('过期、待选客户排期可保存草稿，不可占用。已过期排期不计需求',()=>{
  const p=createPlanner(stock)
  const past=plan(p,'已过期',[line(35)],'2026-12-14')
  const missing={...plan(p,'待选',[line(12)]),company:'  '}
  for(const draft of [past,missing]){
    assert.ok(p.submit(draft).row)
    for(const mode of ['hold',true])assert.ok(p.submit(draft,mode).error)
  }
  assert.equal(p.snapshot()[0].demand,12)
  assert.equal(p.review(plan(p,'当天',[line(5)]))[0].total,17)
  assert.equal(p.snapshot()[0].available,52)
})

test('预占立即计入，手动释放和到期都回到草稿，不接受超时确认',()=>{
  let now=0
  const p=createPlanner(stock,{now:()=>now,ttl:1000})
  const a=plan(p,'预占',[line(30)])
  const b=plan(p,'其他客户',[line(9)],'2026-12-20')
  assert.equal(p.submit(a,'hold').row.expiresAt,1000)
  assert.equal(p.snapshot()[0].available,22)
  assert.equal(p.review(b)[0].shortBy,1)
  assert.ok(p.submit(b,true).error)
  assert.equal(p.release(a.id).row.state,'draft')
  assert.ok(p.release(a.id).error)
  assert.equal(p.snapshot()[0].available,52)
  assert.equal(p.snapshot()[0].demand,30)
  p.submit(a,'hold')
  now=999
  assert.equal(p.list()[0].state,'held')
  now=1000
  assert.ok(p.confirm(a.id).error)
  assert.equal(p.list()[0].state,'draft')
  assert.ok(p.submit(b,true).row)
  assert.equal(p.snapshot()[0].available,43)
})

test('跨仓预占转确认只占一次，分仓发货、取消剩余不回补已发',()=>{
  let now=0
  const p=createPlanner(stock,{now:()=>now,ttl:100})
  const a=plan(p,'分仓',[line(28),line(7,'宁波二仓')])
  const available=()=>p.snapshot()[0].warehouses.map(w=>w.available)
  assert.equal(p.submit(a,'hold').row.state,'held')
  assert.deepEqual(available(),[10,7])
  assert.ok(p.ship(a.id,'HX-2604','杭州一仓',1).error)
  assert.equal(p.confirm(a.id).row.state,'confirmed')
  now=101
  assert.ok(p.confirm(a.id).error)
  assert.ok(p.release(a.id).error)
  assert.ok(p.submit(a,true).error)
  for(const q of [0,-1,1.1,29,NaN])assert.ok(p.ship(a.id,'HX-2604','杭州一仓',q).error)
  assert.ok(p.ship(a.id,'HX-2604','未知',1).error)
  assert.equal(p.ship(a.id,'HX-2604','杭州一仓',10).row.lines[0].shipped,10)
  assert.equal(p.ship(a.id,'HX-2604','杭州一仓',8).row.lines[0].shipped,18)
  assert.deepEqual(available(),[10,7])
  assert.equal(p.cancel(a.id).row.state,'cancelled')
  assert.ok(p.cancel(a.id).error)
  assert.ok(p.ship(a.id,'HX-2604','杭州一仓',1).error)
  assert.deepEqual(available(),[20,14])
  assert.equal(p.review(plan(p,'新团',[line(30)]))[0].holders[0].qty,18)
})

test('拒绝从草稿伪造已发，全部已发后不可重复发货、取消或改写',()=>{
  const p=createPlanner(stock)
  const a=plan(p,'发完',[{...line(8),shipped:5}])
  assert.equal(p.submit(a,true).row.lines[0].shipped||0,0)
  const ship=qty=>p.ship(a.id,'HX-2604','杭州一仓',qty)
  assert.equal(ship(5).row.state,'confirmed')
  assert.ok(ship(4).error)
  assert.equal(ship(3).row.state,'shipped')
  assert.ok(ship(1).error)
  assert.ok(p.cancel(a.id).error)
  assert.ok(p.submit(a).error)
  assert.equal(p.snapshot()[0].available,44)
  p.reset()
  assert.equal(p.snapshot()[0].available,52)
})
