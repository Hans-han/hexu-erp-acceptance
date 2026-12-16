import React,{useState} from 'react'
import {IconArrowLeft,IconArrowRight,IconSearch,IconChevronRight,IconChevronDown,IconInfoCircle,IconChartBar,IconCalculator,IconCalendarMonth} from '@tabler/icons-react'
import {Tabs,Tag,DayPick,Button,money,shortDate} from './ui.jsx'
import {clients,FIRST_DAY,shift,spend} from './model.js'
import {idsOf,cost,growth,period,dates,mtd,accountList} from './reporting.js'
import {Trend,clientRoute,Change,ClientName} from './Overview.jsx'
import {Rebate} from './Rebate.jsx'
import {adDirectory} from './adDirectory.js'
import {companyAccounts,ownedSpend} from './liveModel.js'
import {fixedCompany} from './liveReporting.js'
import './ads.css'

const views=[['daily','日耗明细'],['rebate','返点试算'],['month','月度核对']]
const displayDay=d=>shortDate(d)+' · '+['周日','周一','周二','周三','周四','周五','周六'][new Date(d+'T00:00Z').getUTCDay()]
const valueLabel=r=>r.missing?'资料不全':r.zeroBase?'两种试算':money(r.bonus)

function AdDirectory({day,setDay,go,route,directory,update}){
 const {q,open,activeOnly}=directory, accounts=route.view==='accounts'
 const {rows,companies}=adDirectory(day,q,activeOnly)
 const prevDay=shift(day,-1)
 const filterKey=`${day}|${q}|${activeOnly?1:0}`
 const [closed,setClosed]=useState({key:'',ids:[]})
 const closedIds=closed.key===filterKey?closed.ids:[]
 const hasPartial=!accounts&&companies.some(c=>c.matches.length<c.accounts.length)

 function detail(c,view,id=''){go({...clientRoute(c,view,id),origin:accounts?'accounts':'clients',scroll:window.scrollY})}
 function clientActions(c){return <div className="action-pair"><Button kind="link" onClick={()=>detail(c,'daily','')}>客户日耗</Button><Button kind="link" onClick={()=>detail(c,'rebate','')}>客户返点</Button></div>}
 function accountActions(c,id){return <div className="action-pair"><Button kind="link" onClick={()=>detail(c,'daily',id)}>查日耗</Button><Button kind="link" onClick={()=>detail(c,'rebate',id)}>试算返点</Button></div>}

 function toggleClient(id,partial,expanded){
  if(partial){
   setClosed({key:filterKey,ids:expanded?[...closedIds,id]:closedIds.filter(x=>x!==id)})
  }else{
   update({open:expanded?open.filter(x=>x!==id):[...open,id]})
  }
 }

 function accountRow(a,sub=false){
  const v=spend(a.id,day)
  return <tr className={sub?'ads-sub':''} key={a.id}>
   <td><button className="account-link" onClick={()=>detail(a.client,'daily',a.id)}>{a.name}<small>{a.id}</small></button></td>
   <td className="ax-other">{sub?'':a.client.name}</td>
   <td className="num">{money(v)}</td><td className="num ax-other"><Change value={growth(v,spend(a.id,prevDay))}/></td>
   <td className="num ax-other">{money(mtd([a.id],day))}</td>
   <td className="num">{accountActions(a.client,a.id)}</td></tr>
 }

 function clientRow(c){
  const total=c.accounts.length, matchedCount=c.matches.length, partial=matchedCount<total
  const expanded=partial?!closedIds.includes(c.id):open.includes(c.id)
  return <React.Fragment key={c.id}>
   <tr><td><div className="row"><button className="ax-expand" aria-label={(expanded?'收起':'展开')+c.name+'账户'} aria-expanded={expanded} onClick={()=>toggleClient(c.id,partial,expanded)}>{expanded?<IconChevronDown size={15}/>:<IconChevronRight size={15}/>}</button>
    <ClientName client={c} onClick={()=>detail(c,'daily','')}/></div></td>
   <td className="ax-other">{partial?`匹配 ${matchedCount} / ${total} 户`:`${total} 户`}</td>
   <td className="num"><b>{money(c.full.today)}</b></td><td className="num ax-other"><Change value={c.full.change}/></td><td className="num ax-other">{money(c.full.month)}</td>
   <td className="num">{clientActions(c)}</td></tr>
   {expanded&&partial&&matchedCount>1&&<tr className="ads-sub">
     <td>筛选账户小计</td><td className="ax-other">{matchedCount} 户</td><td className="num">{money(c.matched.today)}</td>
     <td className="num ax-other"><Change value={c.matched.change}/></td>
     <td className="num ax-other">{money(c.matched.month)}</td><td/></tr>}
   {expanded&&c.matches.map(a=>accountRow(a,true))}</React.Fragment>
 }

 function selectMatch(e){
  if(e.key!=='Enter'||e.nativeEvent.isComposing||!q.trim())return
  if(!accounts&&companies.length===1&&companies[0].name.toLowerCase().replace(/\s/g,'').includes(q.toLowerCase().replace(/\s/g,''))){
   detail(companies[0],'daily')
  }else if(rows.length===1)detail(rows[0].client,'daily',rows[0].id)
 }
 function clear(){
  update({q:'',open:[],activeOnly:false})
  setClosed({key:'',ids:[]})
 }

 return <div className="stack ad-root">
  <div className="page-heading"><h1>客户与广告</h1><DayPick day={day} setDay={setDay}/></div>
  <Tabs options={[['clients','客户清单'],['accounts','投放账户']]} value={accounts?'accounts':'clients'} onChange={view=>go({page:'ads',view})}/>
  <section className="panel">
   <div className="panel-head ax-filter"><label className="ax-query"><IconSearch size={17}/><input type="search" placeholder="筛选客户、投放名称或账户 ID" aria-label="筛选客户与账户" value={q} onChange={e=>update({q:e.target.value})} onKeyDown={selectMatch}/></label>
   <label className="ax-active"><input type="checkbox" checked={activeOnly} onChange={e=>update({activeOnly:e.target.checked})}/>仅看当日有消耗</label>
   <span className="ax-meta">{(q||activeOnly)?'匹配 ':''}{companies.length} 家客户 · {rows.length} 个账户</span>
   {(q||activeOnly)&&<Button kind="link" onClick={clear}>查看全部 {accountList.length} 户</Button>}</div>
   {hasPartial&&<div className="ax-scope"><IconInfoCircle size={15}/><span>客户合计包含全部账户。展开后仅列出符合筛选条件的账户。</span></div>}
   {rows.length?<div className="table-wrap ax-list"><table><thead><tr><th>{accounts?'投放账户':'客户名称'}</th><th className="ax-other">{accounts?'所属客户':'账户数'}</th><th className="num">当日消耗</th><th className="num ax-other">较前日</th><th className="num ax-other">本月累计</th><th className="num">操作</th></tr></thead>
   <tbody>{accounts?rows.map(a=>accountRow(a)):companies.map(clientRow)}</tbody></table></div>:<div className="empty">未找到符合条件的账户。<Button kind="link" onClick={clear}>重置筛选</Button></div>}
  </section></div>
}

function Daily({day,setDay,trialIds,c,goView,account,monthly,fixed,range}){
 const ids=fixed?.ids??trialIds
 const n=monthly?+day.slice(-2):7, days=dates(day,n).filter(d=>d>=FIRST_DAY), total=monthly?mtd(ids,day):cost(ids,day), report=period(trialIds,day,range)
 const complete=days.filter(d=>cost(ids,d)!=null).length
 const accounting=fixed?fixed.accounts:account?c.accounts.filter(a=>a.id===account):ids.companyId?companyAccounts(ids.companyId,days):c.accounts
 const columnCost=(a,date)=>fixed?ownedSpend(a.id,date,c.id):a.byDay?a.byDay.get(date)??null:spend(a.id,date)
 return <>
 <div className="panel ax-totals">
  <div><span>{monthly?'本月累计消耗':'当日全域消耗'}</span><strong>{money(total)}</strong></div>
  <div><span>{monthly?'已覆盖日期':'较前日'}</span><strong>{monthly?complete+' / '+n+' 天':<Change value={growth(total,cost(ids,shift(day,-1)))}/>}</strong></div>
  <div><span>{monthly?'日均消耗':'本月累计消耗'}</span><strong>{money(monthly?(total==null?null:Math.round(total/days.length)):mtd(ids,day))}</strong></div>
  <div><span>{range?shortDate(range.start)+' – '+shortDate(range.end)+' 返点':'近 7 天返点试算'}{fixed&&' · 完整归属'}</span><strong>{valueLabel(report)}</strong></div>
  <Button kind="primary" onClick={()=>goView('rebate',day)}><IconCalculator size={16}/>试算返点</Button>
 </div>
 {!monthly&&<Trend ids={ids} day={day} onDate={setDay}/>}
 <section className="panel">
  <div className="panel-head"><h2>{monthly?'月内逐日核对':'近 7 天明细'}</h2><span className="muted sub">{shortDate(days[0])} – {shortDate(day)} · 期内 {accounting.length} 个账户</span></div>
  <div className="table-wrap ax-records"><table><thead><tr><th>业务日期</th>{accounting.length>1&&accounting.map(a=><th key={a.id} className="num ax-other">{a.name} · {a.id.slice(-4)}</th>)}<th className="num">全域消耗</th><th className="num">较前日</th><th className="num">操作</th></tr></thead>
   <tbody>{[...days].reverse().map(date=>{const amount=cost(ids,date);return <tr key={date}><td>{displayDay(date)}</td>
   {accounting.length>1&&accounting.map(a=><td key={a.id} className="num ax-other">{money(columnCost(a,date))}</td>)}
   <td className="num"><b>{money(amount)}</b></td><td className="num"><Change value={growth(amount,cost(ids,shift(date,-1)))}/></td>
   <td className="num"><Button kind="link" onClick={()=>goView(monthly?'daily':'rebate',date)}>{monthly?'查日耗':'试算返点'}</Button></td></tr>})}</tbody></table></div>
 </section>
 {complete<days.length&&<p className="sub">“—” 表示缺少完整数据或当期归属不同，未按零消耗计算。</p>}
 {!fixed&&!account&&ids.companyId&&<p className="sub">按每日账户归属汇总。转户前后的消耗分别计入当日所属客户，其他客户名下的金额显示“—”。</p>}
 {monthly&&<p className="sub">{account&&'仅统计所选账户归属当前客户的日期。'}缺报时不补零，此页仅核对，不执行月结。</p>}
 </>
}
export function Ads({route,day,setDay,go,directory,update,rates,setRates,range,setRange}){
 const c=clients.find(c=>c.id===route.client)
 if(route.client&&(!c||route.account&&!c.accounts.some(a=>a.id===route.account)))return <section className="stack">
   <div className="page-heading"><h1>客户与广告</h1><DayPick day={day} setDay={setDay}/></div>
   <div className="panel empty">所选日期没有该客户或账户的归属记录，请选择其他日期。<Button kind="link" onClick={()=>go({page:'ads'})}>返回客户清单</Button></div>
 </section>
 if(!c)return <AdDirectory {...{route,day,setDay,go,directory,update}}/>
 const {account='',view='daily'}=route
 const ids=account?[account]:idsOf(c)
 const fixed=!account&&ids.companyId&&route.fixedDay&&view!=='rebate'?fixedCompany(c.id,route.fixedDay):null
 const key=c.id+'-'+account, goView=(v,d)=>go({...route,view:v,fixedDay:v==='rebate'?undefined:fixed?.day},d)
 return <div className="stack ad-root">
  <div className="ax-crumb"><button onClick={()=>go({page:'ads',view:route.origin||'clients',restore:route.scroll})}><IconArrowLeft size={15}/>客户与广告</button><IconChevronRight size={14}/>{c.name}</div>
  <div className="page-heading ax-detail"><div className="row">
  <span className={'client-logo '+c.id}>{c.name[0]}</span>
  <label className="ax-client"><select value={c.id} aria-label="选择客户" onChange={e=>go({...route,client:e.target.value,account:'',fixedDay:undefined})}>{clients.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}</select><IconChevronDown size={17}/></label>
  <select className="ax-which" aria-label="选择投放账户" value={account} onChange={e=>go({...route,account:e.target.value,fixedDay:undefined})}><option value="">{fixed?'固定对比 '+fixed.accounts.length+' 户':'全部账户（当日 '+c.accounts.length+' 户）'}</option>{c.accounts.map(a=><option key={a.id} value={a.id}>{a.name} · {a.id.slice(-4)}</option>)}</select>
  </div><DayPick day={day} setDay={setDay} label="核对截止日"/></div>
  <Tabs label="客户业务" options={views} value={view} onChange={goView}/>
  {ids.companyId&&view!=='rebate'&&<div className="row">
   <div className="seg" role="group" aria-label="消耗统计范围">
    <button aria-pressed={!fixed} onClick={()=>fixed&&go({...route,fixedDay:undefined})}>按每日归属</button>
    <button aria-pressed={!!fixed} onClick={()=>!fixed&&go({...route,fixedDay:day})}>仅比较当前账户</button>
   </div>
   {fixed&&<span className="muted sub">固定 {fixed.day} 所属的 {fixed.accounts.length} 户。跨客户或缺报显示“—”。返点仍按完整归属校验。</span>}
  </div>}
  {view==='rebate'?<Rebate key={key+day} ids={ids} day={day} setDay={setDay} pct={rates[key]??''} setPct={value=>setRates(old=>({...old,[key]:value}))} range={range} setRange={setRange}/>:<Daily trialIds={ids} {...{day,setDay,c,goView,account,fixed,range}} monthly={view==='month'}/>}
 </div>
}
