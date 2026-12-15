import test from 'node:test'
import assert from 'node:assert/strict'
import {calc,clients,FIRST_DAY,LAST_DAY,manualTrial,shift,spend} from '../src/model.js'
import {idsOf,allIds,cost,mtd,period,defaults} from '../src/reporting.js'
import {ledgerRows} from '../src/ledger.js'

test('每日客户、账户、总览、月内累计和试算均能从原始日报复算到分', () => {
  for(const ids of [allIds,...clients.map(idsOf),...allIds.map(id=>[id])]){
    let sum=0
    for(let day=FIRST_DAY;day<=LAST_DAY;day=shift(day,1)){
      if(day.endsWith('-01'))sum=0
      const daily=ids.reduce((n,id)=>n+spend(id,day),0)
      sum+=daily
      assert.equal(cost(ids,day),daily)
      assert.equal(mtd(ids,day),sum)
      const r=period(ids,day)
      if(day<shift(FIRST_DAY,13)) assert.equal(r.bonus,null)
      else {
        const {start,end,refStart,refEnd}=defaults(day)
        assert.deepEqual(r,calc(ids,start,end,refStart,refEnd))
        assert.equal(r.total,Array.from({length:7},(_,i)=>cost(ids,shift(day,-i))).reduce((a,b)=>a+b,0))
      }
    }
  }
})

test('缺日报或账户时不补零，重复 ID 只汇总一次',()=>{
  const a=allIds[0]
  for(const ids of [[],[a,'unknown']]){
    assert.equal(cost(ids,LAST_DAY),null)
    assert.equal(mtd(ids,LAST_DAY),null)
    assert.equal(period(ids,LAST_DAY).bonus,null)
  }
  assert.equal(cost([a,a],LAST_DAY),4929282)
  assert.equal(mtd([a,a],LAST_DAY),73500000)
  assert.equal(period([a,a],LAST_DAY).bonus,309167)
})

test('对客扣点不改变平台合计，客户合计先合并消耗再封顶',()=>{
  const ids=idsOf(clients[0])
  assert.equal(period(ids,LAST_DAY,null,'0.5').bonus,655892)
  assert.equal(period(ids,LAST_DAY,null,'500').profit,null)
  assert.notEqual(period(ids,LAST_DAY).bonus,ids.reduce((s,id)=>s+period([id],LAST_DAY).bonus,0))
})

test('天数无效或两期重叠不能计算',()=>{
  for (const n of [0,-1,1.5,367,Infinity,'7',null]){
    for (const r of [manualTrial('10','20',n,7,0),manualTrial('10','20',7,n,0)]){
      assert.equal(r.invalidPeriod,true)
      assert.equal(r.avg,null)
      assert.equal(r.profit,null)
    }
  }
  assert.equal(calc(allIds, '2026-12-07', LAST_DAY,'2026-12-01','2026-12-07').bonus,null)
})

test('首页逾期提醒按业务日期计算，不提前冲销或提前催收',()=>{
  const byDay=d=>ledgerRows('receive','2026-12-'+d).find(r=>r.no==='YS-1201')
  assert.equal(byDay('07').left,824000)
  assert.equal(byDay('08').left,328000)
  assert.equal(byDay('10').state,'待收')
  assert.equal(byDay('11').state,'已逾期')
})
