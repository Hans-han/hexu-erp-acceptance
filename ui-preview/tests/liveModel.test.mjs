import test from 'node:test'
import assert from 'node:assert/strict'
import {initializeAds,selectAdsDay,clients,coverage,spend,calc,manualTrial,shift,FIRST_DAY,LAST_DAY} from '../src/liveModel.js'
import {allIds,accountList,idsOf,overviewCost,cost,period,mtd} from '../src/liveReporting.js'

const id='9007199254740993'
const row=(amount,adv=id,co='5',name='甲',mismatch=false)=>[adv,'店铺 '+adv,co,name,amount,mismatch]
const feed=days=>({source:'qianchuan_agent',days})
const start='2026-07-01',end='2026-07-14'
function weeks(){
  return Object.fromEntries(Array.from({length:14},(_,i)=>[shift(start,i), [row(i<7?5000000:5500000)]]))
}
test('真实日报接口保持长 ID，区分同名客户，金额缺失不补零，空日没有假数据',()=>{
  initializeAds(feed({[start]:[row(0),row(null,'4','6')],'2026-07-02':[],[end]:[row(30)]}))
  assert.equal(FIRST_DAY,start)
  assert.equal(LAST_DAY,end)
  assert.equal(overviewCost(start),null)
  assert.equal(overviewCost(end),30)
  assert.equal(overviewCost('2026-07-02'),null)
  selectAdsDay(start)
  assert.equal(clients.length,2)
  assert.deepEqual(new Set(allIds),new Set([id,'4']))
  assert.equal(accountList.find(a=>a.id===id).client.id,'5')
  assert.equal(spend(id,start),0)
  assert.equal(spend('4',start),null)
  assert.equal(coverage(start).missing,1)
  selectAdsDay('2026-07-02')
  assert.deepEqual(allIds,[])
  assert.deepEqual(clients,[])
  assert.deepEqual(accountList,[])
  assert.equal(cost(allIds,start),null)
  assert.equal(cost(allIds,end),30)
  initializeAds(null,'2026-07-15')
  assert.equal(LAST_DAY,'2026-07-15')
  assert.equal(spend(id,start),null)
  assert.equal(overviewCost(end),null)
})
test('全域按当日快照统计，账户归属改变时不能转嫁历史金额或跨客户试算',()=>{
  const data=weeks()
  data[start]=[row(300,id,'1','旧企业'),row(800,'3')]
  initializeAds(feed(data))
  assert.equal(overviewCost(start),1100)
  assert.equal(cost(allIds,start),1100)
  assert.equal(spend(id,start),null)
  assert.equal(mtd([id],end),null)
  assert.equal(period([id],end).missing,true)
  selectAdsDay(start)
  assert.equal(spend(id,start),300)
  assert.equal(spend(id,end),null)
  assert.equal(accountList.find(a=>a.id===id).client.id,'1')
  assert.equal(overviewCost(end),5500000)
})
test('两期试算与手动输入同分，缺日报不计奖，归属有冲突的账户只显示消耗',()=>{
  const data=weeks()
  initializeAds(feed(data))
  const result=period(idsOf(clients[0]),end,null,'0.5')
  assert.equal(result.bonus,309167)
  assert.equal(result.profit,116667)
  assert.deepEqual(result,manualTrial('385000','350000',7,7,'0.5'))
  assert.equal(mtd([id],end),73500000)
  delete data[start]
  initializeAds(feed(data))
  assert.equal(period([id],end).bonus,null)
  assert.equal(mtd([id],end),null)
  data[start]=[row(5000000,id,'5','甲',true)]
  initializeAds(feed(data))
  assert.equal(coverage(start).mismatches,1)
  assert.equal(period([id],end).bonus,null)
  assert.equal(overviewCost(start),5000000)
  assert.equal(spend(id,start),5000000)
  data[start]=[row(0,id,'5','')]
  initializeAds(feed(data))
  assert.equal(coverage(start).unmapped,1)
  assert.equal(period([id],end).bonus,null)
})
test('客户全户试算不遗漏消失账户，单户可以独立核对',()=>{
  const data=weeks()
  data[start].push(row(1000,'3'))
  initializeAds(feed(data))
  assert.equal(period(idsOf(clients[0]),end).missing,true)
  assert.equal(period([id],end).bonus,309167)
})
test('拒绝格式错误的响应且清空旧状态',()=>{
  for(const bad of [feed({'2026-02-29':[row(1)]}),feed({[end]:[row(30),row(5)]}),
    feed({[end]:[row(2**53)]}),feed({[end]:[row(-1)]}),feed({[end]:[row(true)]}),
    feed({[end]:[row(30,1)]}),feed({[end]:[row(33,id,'5','甲','false')]}),{source:'other',days:weeks()}]){
    initializeAds(feed(weeks()))
    assert.throws(()=>initializeAds(bad))
    assert.equal(overviewCost(start),null)
    assert.deepEqual(clients,[])
  }
})
test('2026 年算法不套用到其他年份，重叠日期拒绝试算',()=>{
  initializeAds(feed({'2027-01-01':[row(100)],'2027-01-02':[row(200)]}))
  assert.equal(calc([id],'2027-01-02','2027-01-02','2027-01-01','2027-01-01').bonus,null)
  initializeAds(feed(weeks()))
  assert.equal(calc([id],end,end,start,end).bonus,null)
})
test('零基数按正式规则先把各项计至分，再将合计打七折，扣点不打折且不自动入账',()=>{
  for(const [n,expected] of [[34,[1,1]],[92,[1,1]],[10046,[106,176]],[10099,[106,176]],[1611846,[16925,28207]]]){
    initializeAds(feed({[start]:[row(0)],[end]:[row(n)]}))
    const auto=calc([id],end,end,start,start,'1')
    assert.equal(auto.bonus,null)
    assert.equal(auto.profit,null)
    assert.equal(auto.zeroBase,true)
    assert.deepEqual(auto.scenarios.map(s=>s.bonus),expected)
    assert.deepEqual(auto,manualTrial((n/100).toFixed(2),'0',1,1,'1'))
    for(const s of auto.scenarios){
      assert.equal(s.bonus,s.incrementBonus+s.growthBonus)
      assert.equal(s.profit,s.bonus-Math.floor((n+50)/100))
    }
  }
})
test('同公司多种名称与跨公司合并都不得自动奖励',()=>{
  const rows=[row(150),row(350,'2','5','乙'),row(50,'3','8','甲')]
  initializeAds(feed({[start]:rows,[end]:rows}))
  assert.equal(coverage(end).mismatches,2)
  assert.equal(overviewCost(end),550)
  assert.equal(calc([id],end,end,start,start).bonus,null)
  assert.equal(calc(['3'],end,end,start,start).bonus,0)
  assert.match(calc([id,'3'],end,end,start,start).missingReason,/同一客户/)
})
test('已消失账户按截止日前最后归属核查，后续新户或转户不改变历史试算',()=>{
  const data=weeks()
  data['2026-06-28']=[row(100,'3')]
  data['2026-07-15']=[row(200),row(100,'3','8','乙'),row(90,'4')]
  initializeAds(feed(data))
  selectAdsDay(end)
  const result=period(idsOf(clients[0]),end)
  assert.equal(result.bonus,null)
  assert.match(result.missingReason,/历史账户/)
  assert.equal(period([id],end).bonus,309167)
  data['2026-06-29']=[row(100,'3','8','乙')]
  initializeAds(feed(data))
  selectAdsDay(end)
  assert.equal(period(idsOf(clients[0]),end).bonus,309167)
})
