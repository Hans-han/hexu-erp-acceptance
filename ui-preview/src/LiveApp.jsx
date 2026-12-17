import {onWorkspaceHistory} from './workspaceHistory.js'
import React,{useEffect,useEffectEvent,useLayoutEffect,useMemo,useRef,useState} from 'react'
import {IconLayoutDashboard,IconUsers,IconPackages,IconReceipt,IconSearch,IconSettings,IconChevronDown,IconCalendarPlus,IconCalculator,IconBuildingWarehouse,IconDeviceDesktop,IconArrowRight,IconSpeakerphone,IconFileInvoice,IconArrowUpRight,IconSparkles,IconCalendarMonth,IconChartBar} from '@tabler/icons-react'
import {clients,LAST_DAY,spend,selectAdsDay,accountList,accountsOn,nearestAssignment} from './liveModel.js'
import {Overview,clientRoute} from './LiveOverview.jsx'
import {searchChoice} from './searchChoice.js'
import {adTarget,nextScope} from './viewScope.js'
import {Ads} from './Ads.jsx'
import {LiveTrade as Trade} from './LiveTrade.jsx'
import {pullPlanSummary} from './liveFinance.js'
import {LiveFinance as Finance} from './LiveFinance.jsx'
import {stockSummary} from './stockSummary.js'
import {useStockRefresh} from './StockRefresh.jsx'
import {stockView,hotCheckText} from './liveTrade.js'
import {stockName,stockSpec,stockUnit} from './stockDisplay.js'
import {ContractPanel} from './ContractPanel.jsx'
import {useRead,post,bindSession} from './liveApi.js'
import {Button,Modal,Drawer,Close,DayPick,money} from './ui.jsx'
import {EmployeeAssistant} from './EmployeeAssistant.jsx'
import './shell.css'
const nav=[['home','工作台',IconLayoutDashboard],['ads','客户与广告',IconUsers],['trade','分销',IconPackages],['finance','财务',IconReceipt]]
const initial={page:'home'}
const stockAlerts={page:'trade',view:'stock',status:'alerts'}
const defaultThreshold=10
const directoryDefault={q:'',activeOnly:false,open:[]}
const pages=[
 ['工作台','经营概览 待办 作业看板',initial],
 ['客户清单','广告 客户与广告 代理经营',{page:'ads'}],
 ['投放账户','消耗与余额 日耗核对 千川',{page:'ads',view:'accounts'}],
 ['开团管理','排期 认领 日历',{page:'trade',view:'groups'}],
 ['订单明细','销售 销售单',{page:'trade',view:'orders'}],
 ['商品与库存','商品资料 仓库 货号 分仓 库存管理 库存总表',{page:'trade',view:'stock'}],
 ['库存预警','库存告警',stockAlerts],
 ['合计为负','负库存',{page:'trade',view:'stock',status:'deficit'}],
 ['分仓为负','分仓异常',{page:'trade',view:'stock',status:'negative'}],
 ['客户应收','应收应付 台账 财务 逾期',{page:'finance',view:'receive'}],
 ['品牌应付','应付原单 品牌原单对账',{page:'finance',view:'pay'}],
 ['客户资金','预存 垫款回款',{page:'finance',view:'funds'}]
]
const Mark=()=> <span className="brand-mark" aria-hidden="true"><i/><i/><i/></span>
function Finder({go,close,last,day,pick,adAccess,stock}){
 const [q,query]=useState(''),[cursor,select]=useState(null)
 const term=q.toLowerCase().trim().replace(/[\s，,]/g,''),options=[]
 function add(group,icon,label,detail,r,tag='',words=''){
  if(!term||[label,group==='功能页面'?'':detail,words].join('').replace(/[\s，,]/g,'').toLowerCase().includes(term))options.push({group,icon,label,detail,r,tag})
 }
 const client=clients.find(c=>c.id===last?.client)
 const meta=client?client.name+(last.account?' · '+last.account.slice(-4):' · 全部账户'):'选择客户或账户'
 const target=view=>last?{...last,view}:{pick:view}
 if(term||pick){
  clients.forEach(c=>add('客户合计',IconUsers,c.name,c.accounts.length+' 个账户',clientRoute(c,pick||'daily'),'全部账户',c.id))
  accountList.forEach(a=>add('投放账户',IconSpeakerphone,a.name,a.client.name+' · '+a.id,clientRoute(a.client,pick||'daily',a.id),money(spend(a.id,day))))
 }
 const historyMatch=adAccess&&/^\d+$/.test(term)&&!accountList.some(a=>a.id===term)
   ?nearestAssignment(day,'',term):null
 if(historyMatch){
  const {name,client,account,day:recordDay}=historyMatch
  options.unshift({group:'其他日期的投放账户',icon:IconCalendarMonth,label:name+' · '+recordDay,
    detail:account+' · 切换到有归属的日期',r:{page:'ads',client,account,view:pick||'daily'},date:recordDay,tag:'按该日查看'})
 }
 if(!pick){
  if(adAccess){
  add('功能页面',IconCalculator,'返点试算',meta,target('rebate'),'核算','利润 政策')
  add('功能页面',IconChartBar,'日耗明细',meta,target('daily'),'查看','千川日耗核对')
  add('功能页面',IconCalendarMonth,'月度核对',meta,target('month'),'查看','月结 月账单')
  }
  for(const [label,words,r] of pages)if(adAccess||r.page!=='ads'&&r.view!=='orders')add('功能页面',IconArrowUpRight,label,'',r,'打开',words)
  if(term){
   if(adAccess)add('吉客云查询',IconFileInvoice,'搜索销售单',q.trim(),{page:'trade',view:'orders',q:q.trim()},'查询')
   add('吉客云查询',IconBuildingWarehouse,'搜索库存',q.trim(),{page:'trade',view:'stock',q:q.trim()},'查询')
  }
 }
 const rows=stock.data?.jackyun?.rows
 const preferred=historyMatch?-1:searchChoice(options,q,Array.isArray(rows)?rows:[],adAccess)
 const [pending,waitForStock]=useState(false)
 const idx=cursor??preferred
 const ref=useRef(null)
 useEffect(()=>{ref.current?.querySelector('.chosen')?.scrollIntoView({block:'nearest'})},[idx,q])
 function choose(i){
  const item=options[i]
  if(item)go(item.r,item.date)
 }
 useEffect(()=>{
  if(pending&&!stock.loading){
   waitForStock(false)
   if(options[preferred]?.r.view==='stock')choose(preferred)
  }
 },[pending,stock.loading,preferred])
 function key(e){
  if(e.nativeEvent.isComposing||e.keyCode===229)return
  if(e.key==='Escape'){e.preventDefault();close();return}
  if(!options.length)return
  if(e.key==='Enter'){
   e.preventDefault()
   if(idx<0&&stock.loading&&!historyMatch)waitForStock(true)
   else choose(idx)
  }
  if(['ArrowUp','ArrowDown'].includes(e.key)){
   e.preventDefault()
   waitForStock(false)
   const step=e.key==='ArrowUp'?-1:1
   const next=idx<0?(step===1?0:options.length-1):(idx+step+options.length)%options.length
   select(next)
   if(e.currentTarget===ref.current)ref.current.querySelectorAll('.option')[next]?.focus()
  }
 }
 return <Modal onClose={close} title={pick?"选择客户或账户":"全局搜索"}>
  <div className="query-top"><IconSearch size={21}/><input type="search" aria-label="全局搜索" value={q} aria-controls="search-results" aria-activedescendant={idx>=0?'result-'+idx:undefined} onKeyDown={key} placeholder={pick?'选择客户或账户 · 输入名称或尾号':adAccess?'搜索客户、账户、订单、商品或功能':'搜索商品或功能'} onChange={e=>{query(e.target.value);select(null);waitForStock(false)}}/><Close onClick={close}/></div>
  {term&&preferred<0&&options.length>0&&<div role="status" className="search-guide">
   {historyMatch?day+' 无此账户归属，请确认查询日期。':stock.loading?'正在核对库存货号，可直接选择查询方式。':'请点选查询方式，或用方向键选中后再按回车。'}
  </div>}
  <div id="search-results" className="choices" ref={ref} onKeyDown={key}>
   {options.map(({group,icon:Icon,label,detail,r,tag},i)=><React.Fragment key={i}>{group!==options[i-1]?.group&&<div className="option-label">{group}</div>}
    <button id={'result-'+i} className={'option '+(idx===i?'chosen':'')} onFocus={()=>{select(i);waitForStock(false)}} onClick={()=>choose(i)}><Icon size={19}/><span className="name">{label}{detail&&<small>{detail}</small>}</span><span className="hint">{i===preferred&&r.view==='stock'&&q.trim()?'匹配货号或条码':tag}</span><IconArrowRight size={15}/></button>
   </React.Fragment>)}
   {!options.length&&<p className="empty">{pick?'暂无匹配的客户或账户。':'没有匹配项。试试账号尾号或商品名。'}</p>}
  </div>
  <div className="query-foot">↑ ↓ 选择　 ↵ 打开　 Esc 关闭</div>
 </Modal>
}

function job(session){
 return {admin:'管理员',operations:'运营',finance:'财务',editor:'编辑'}[session.role]||
   (session.can_edit_groups?'开团编辑':'只读查询')
}

function Preferences({session,close,open}){
 const [busy,setBusy]=useState(false),[failure,fail]=useState('')
 async function logout(){
  if(busy)return
  setBusy(true)
  try{
   await post('/api/logout',{})
   bindSession(null)
   location.replace('/')
  }catch{
   setBusy(false)
   fail('未能确认退出，请检查网络并重新退出。')
  }
 }
 const {data,error,loading,retry}=useRead('/api/integrations')
 return <Drawer title="账号与数据" subtitle={session.username+' · '+job(session)} onClose={close}
   footer={<>{failure&&<span role="alert">{failure}</span>}<Button disabled={busy} onClick={logout}>{busy?'正在退出…':'退出登录'}</Button><Button onClick={()=>location.reload()}>重新载入数据</Button></>}>
  <div className="stack extras">
   <div><h3>正式账套</h3><p>业务页面通过 ERP API 查询已同步的数据。{session.agent_feed&&'返点试算仅在本页保留，不入账。'}</p></div>
   <div className="row"><Button kind="primary" onClick={()=>open('helper')}>业务助手</Button>
    <Button onClick={()=>open('feishu')}>我的飞书</Button><Button onClick={()=>open('model')}>AI 设置</Button></div>
   <div><h3>同步记录</h3>{loading?'正在读取…':error?<Button onClick={retry}>重新读取</Button>:data?.live_sources?.map((s,i)=><p className="feed-row" key={i}><b>{s.name||s.channel}</b><span>{s.state||(s.ok===false?'同步异常':'未报告')} · {s.as_of||s.attempted_at||'无同步时间'}
    {s.hot_check&&<small> · 锁定量复核 {s.hot_check.attempted_at} · {s.hot_check.checked_barcodes}/{s.hot_check.total_barcodes} 个活跃条码 {s.hot_check.reason}</small>}
    {s.channel==='supplier'&&s.as_of&&s.attempted_at&&<small> · 本轮尝试 {s.attempted_at}</small>}
    {s.channel==='supplier'&&pullPlanSummary(s.pull_plan)&&<small> · {pullPlanSummary(s.pull_plan).label}</small>}</span></p>)}</div>
   {session.can_manage_contracts&&<Button onClick={()=>open('contracts')}>返点合同</Button>}
  </div>
 </Drawer>
}

function QuickLookup({day,go,last,adAccess}){
 const [query,type]=useState(''),[date,change]=useState(day),[stock,toggle]=useState(!adAccess)
 const req=useRead(stock?'/api/trade/stock?include_jackyun=1':'')
 const result=useMemo(()=>stockView(req.data,query),[req.data,query])
 const items=useMemo(()=>result.partial?result.rows:stockSummary(result.rows).groups,[result])
 const accounts=useMemo(()=>accountsOn(date),[date])
 const matches=accounts.filter(a=>query.trim()?[a.name,a.client.name,a.id].some(x=>x.toLowerCase().includes(query.toLowerCase().trim())):
     !last||a.client.id===last.client&&(!last.account||a.id===last.account))
 return <div className="stack live-helper">
   <div className="row">{adAccess&&<Button kind={stock?'plain':'primary'} onClick={()=>{type('');toggle(false)}}>账户消耗</Button>}
    <Button kind={stock?'primary':'plain'} onClick={()=>{type('');toggle(true)}}>吉客云库存</Button></div>
   <input type="search" value={query} placeholder={stock?'条码、货号或商品名':'客户、账户或尾号'} onChange={e=>type(e.target.value)}/>
   {stock?<><p>{req.loading?'正在读取…':req.error||result.state!=='ready'?'库存暂不可用':(result.partial?'变动记录':'库存快照')+' · '+(req.data.jackyun.end||'时间未提供')+' · '+items.length+(result.partial?' 条明细':' 个规格')+(items.length>20?'，仅显示前 20 项':'')}</p>
    {!req.loading&&!req.error&&result.state==='ready'&&req.data?.jackyun&&
     <p role="status" className={req.data.jackyun.hot_check?.state==='complete'?'sub':'live-warn'}>{hotCheckText(req.data.jackyun)}</p>}
    <table><thead><tr><th>商品</th><th>仓库</th><th>{result.partial?'可用':'合计可用'}</th></tr></thead><tbody>
    {items.slice(0,20).map((r,i)=><tr key={i}><td>{stockName(r)||r.goodsNo} {stockSpec(r)}</td><td>{result.partial?r.warehouseName:r.rows.length===1?r.rows[0].warehouseName:r.warehouseCount+' 仓'}{r.issues?.length>0&&<div className="live-warn">分仓为负</div>}</td><td>{r.useQuantity??'—'} {stockUnit(r)}</td></tr>)}</tbody></table>
    <Button onClick={()=>go({page:'trade',view:'stock',q:query})}>{query.trim()?'查看匹配库存':'查看全部库存'}</Button></>:<>
    <DayPick day={date} setDay={change} label="助手查询日期"/>
    <p>{!query.trim()&&last?'当前客户'+(last.account?' · 尾号 '+last.account.slice(-4):'')+' · ':''}{matches.length} 户 · 按 {date} 的账户归属查询，缺报显示 —</p>
    <table><thead><tr><th>投放账户</th><th>尾号</th><th className="num">当日全域</th></tr></thead>
    <tbody>{matches.map(a=><tr key={a.id}><td><Button kind="link" onClick={()=>go(clientRoute(a.client,'daily',a.id),date)}>{a.name}</Button> · {a.client.name}</td><td>{a.id.slice(-4)}</td><td className="num">{money(a.cost)}</td></tr>)}</tbody></table>
   </>}
  </div>
}

const shortcuts={
 groups:{page:'trade',view:'groups'},orders:{page:'trade',view:'orders'},
 stock:{page:'trade',view:'stock'},products:{page:'trade',view:'stock'},
 ads:{page:'ads',view:'accounts'},rebates:{page:'ads'},advances:{page:'finance',view:'funds'},
 deposits:{page:'finance',view:'funds'},settlements:{page:'finance',view:'receive'}
}
export function App({session,adsError}){
 const adAccess=!!session.agent_feed
 const key=location.hash.slice(1).split('?')[0]
 const shortcut=location.hash==='#stock-alerts'?stockAlerts:Object.hasOwn(shortcuts,key)?shortcuts[key]:initial
 const start=adAccess||shortcut.page!=='ads'&&shortcut.view!=='orders'?shortcut:initial
 const [scope,setScope]=useState({route:start,day:LAST_DAY,range:null,last:null})
 const [tradeDay,setTradeDay]=useState(session.today)
 const {route,day,range}=scope, page=route.page
 selectAdsDay(day)
 const selected=adTarget(route,scope.last)
 const customer=clients.find(c=>c.id===selected?.client)
 const last=customer&&(!selected.account||customer.accounts.some(a=>a.id===selected.account))?selected:null
 const scopeClient=last?customer.name:''
 const missing=selected&&!last
 const nearby=useMemo(()=>missing?nearestAssignment(day,selected.client,selected.account):null,
   [missing,day,selected?.client,selected?.account])
 const [overlay,open]=useState(['center','connections'].includes(key)?'settings':''),[directory,setDirectory]=useState(directoryDefault)
 const [rates,setRates]=useState({}),[message,say]=useState('')
 const timer=useRef(),close=()=>open('')
 function toast(msg){clearTimeout(timer.current);say(msg);timer.current=setTimeout(()=>say(''),2800)}
 function setDay(d){setScope(old=>nextScope(old,old.route,d))}
 function setRange(value){setScope(old=>({...old,range:value}))}
 function clearClient(){
  if(route.client)go({page:'ads'})
  setScope(old=>({...old,last:null,range:null}))
 }

 // Keep search text, identifiers and business dates out of persisted history.
 const entries=useRef(new Map()),index=useRef(0),counter=useRef(0)
 const memory=useRef({})
 function save(){entries.current.set(index.current,{scope,tradeDay,y:scrollY,memory:memory.current})}
 useLayoutEffect(()=>{save();history.replaceState({compact:index.current},'', '/')},[scope,tradeDay])
 // An in-app browser may reuse this tab. The fragment already created a
 // history entry, so consume it without adding a second Back step.
 const openAlertLink=useEffectEvent(()=>{
  setThreshold(defaultThreshold)
  stock.retry()
  go(stockAlerts,undefined,true)
 })
 useEffect(()=>{
  history.scrollRestoration='manual'
  function keys(e){if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'&&!document.querySelector('dialog[open]')){e.preventDefault();open('find')}}
  function pop(e){
   if(location.hash==='#stock-alerts'){openAlertLink();return}
   const prev=entries.current.get(e.state?.compact)
   if(!prev)return
   index.current=e.state.compact
   memory.current=prev.memory
   close();setScope(prev.scope);setTradeDay(prev.tradeDay)
   requestAnimationFrame(()=>window.scrollTo(0,prev.y))
  }
  window.addEventListener('keydown',keys)
  const unsubscribe=onWorkspaceHistory(pop)
  return ()=>{window.removeEventListener('keydown',keys);unsubscribe();clearTimeout(timer.current)}
 },[])
 function go(r,d,replace=false){
  if(r.pick){open('pick-'+r.pick);return}
  if(r.page==='ads'&&!r.client && page!=='ads')setDirectory(directoryDefault)
  const next=nextScope(scope,r,d)
  close();save()
  // Discard abandoned forward entries. Customer data stays in this tab only.
  for(const id of entries.current.keys())if(id>index.current)entries.current.delete(id)
  index.current=++counter.current
  memory.current={}
  if(!replace)history.pushState({compact:index.current},'')
  setScope(next);window.scrollTo(0,0)
 }
 useLayoutEffect(()=>{if(route.restore)window.scrollTo(0,route.restore)},[route])
 function primary(r){if(r.page==='ads')setDirectory(directoryDefault);go(r)}
 // Share one in-memory read between the dashboard and its inventory drill-down.
 // Leaving both screens releases the snapshot. No business data is persisted.
 const needsStock=(page==='home'&&adAccess)||(page==='trade'&&route.view==='stock')||overlay==='find'
 const stock=useRead(needsStock?'/api/trade/stock?include_jackyun=1':'')
 const [threshold,setThreshold]=useState(defaultThreshold)
 const received=useRef(0)
 useEffect(()=>{if(stock.data)received.current=Date.now()},[stock.data])
 useEffect(()=>{
   if(stock.data&&Date.now()-received.current>60000)stock.retry()
 },[page])
 // Watch an explicit refresh across navigation so the dashboard cannot keep the old result.
 const refreshJob=useStockRefresh(session.can_refresh_stock&&page==='trade'&&route.view==='stock',stock.retry)
 const inventory={...stock,threshold,setThreshold,job:refreshJob}
 const props={route,go,day,setDay,tradeDay,setTradeDay,toast,last,scopeClient,clearClient,session,inventory}
 const scopeWarning=missing&&<section className="stack" aria-label="客户范围待选择">
   <div className="page-heading"><h1>{page==='finance'?'财务':'客户与广告'}</h1><DayPick day={day} setDay={setDay} label="核对截止日"/></div>
   <div className="panel stack scope-warning">
    <strong>{nearby?.name||customer?.name||'已选客户'}{selected.account&&' · 账户尾号 '+selected.account.slice(-4)}</strong>
    <p role="status">{day} 没有该客户或账户的归属记录。请重新选择日期或客户，当前不会自动查询全部客户。</p>
    <div className="row">
     {nearby&&<Button kind="primary" onClick={()=>setDay(nearby.day)}>查看 {nearby.day}</Button>}
     {customer&&<Button onClick={()=>go(clientRoute(customer))}>查看该客户当天全部账户</Button>}
     <Button onClick={()=>open('pick-daily')}>更换客户</Button>
     <Button kind="link" onClick={clearClient}>{page==='finance'?'查看全部获准客户':'返回客户清单'}</Button>
    </div>
   </div>
 </section>
 const business={...props,day:tradeDay,setDay:setTradeDay}
 const menu=nav.filter(([page])=>page!=='ads'||adAccess).map(([key,label,Icon])=><button key={key} aria-current={page===key?'page':undefined} className={'rail-btn '+(page===key?'on':'')} onClick={()=>primary({page:key})}><Icon size={19}/>{label}</button>)
 return <>
  <aside className="rail" aria-label="主导航">
   <button className="brand-ux" onClick={()=>go(initial)}><Mark/><strong>禾序</strong><small>ERP</small></button>
   <div className="rail-group"><span className="rail-label">工作空间</span>{menu}</div>
   <div className="rail-group"><span className="rail-label">常用操作</span>
    {adAccess&&<button className="rail-btn" onClick={()=>go(last?{...last,view:'rebate'}:{pick:'rebate'})}><IconCalculator size={19}/>返点试算</button>}
    <button className="rail-btn" onClick={()=>go({page:'trade',view:'groups'})}><IconCalendarPlus size={19}/>开团排期</button>
    <button className="rail-btn" onClick={()=>go({page:'trade',view:'stock'})}><IconBuildingWarehouse size={19}/>查库存</button>
   </div>
   <div className="rail-bottom">
    <button className="rail-btn" onClick={()=>open('helper')}><IconSparkles size={19}/>业务助手</button>
    <button className="rail-btn" onClick={()=>open('settings')}><IconSettings size={19}/>设置</button>
    <button className="rail-user" onClick={()=>open('settings')}><span className="avatar">{session.username[0]}</span><span>{session.username}<small>{job(session)}</small></span><IconChevronDown size={15}/></button>
   </div>
  </aside>
  <div className="frame">
   <header className="bar">
    <button className="mobile-menu" aria-label="返回工作台" onClick={()=>go(initial)}><Mark/><strong>禾序</strong></button>
    <button className="finder" aria-label="全局搜索" onClick={()=>open('find')}><IconSearch size={17}/><span>{adAccess?'搜索客户、账户、订单或商品':'搜索商品或功能'}</span><kbd>⌘ K</kbd></button>
    {last&&!route.client&&<div className="scope-chip">
     <button aria-label="返回当前客户" onClick={()=>go(last)}>{scopeClient} · {last.account?last.account.slice(-4):'全部账户'}</button>
     <button aria-label="清除当前客户" onClick={clearClient}>×</button>
    </div>}
    <div className="bar-tools"><button className="mode-info" onClick={()=>open('settings')}><IconDeviceDesktop size={15}/>正式账套<span className="wide"> · 同步记录</span></button>
    <button className="only-mobile icon-btn" aria-label="业务助手" onClick={()=>open('helper')}><IconSparkles size={19}/></button>
    <button className="only-mobile icon-btn" aria-label="设置" onClick={()=>open('settings')}><IconSettings size={19}/></button></div>
   </header>
   <main>{missing&&page!=='ads'&&page!=='finance'&&<aside className="live-warn" role="status">
    {nearby?.name||'已选客户'}在 {day} 无对应归属。<Button kind="link" onClick={()=>go(selected)}>重新选择日期或客户</Button>
   </aside>}{adsError&&<div className="panel live-warn" role="alert">{adsError} <Button onClick={()=>location.reload()}>重新读取</Button></div>}{page==='home'?(adAccess?<Overview {...props} range={range}/>:<div className="stack">
    <h1>经营工作台</h1><section className="panel stack"><h2>常用业务</h2>
    <div className="row"><Button kind="primary" onClick={()=>go(shortcuts.groups)}>查看开团排期</Button>
    <Button onClick={()=>go(shortcuts.stock)}>查看库存</Button>
    <Button onClick={()=>go(shortcuts.settlements)}>核对应收应付</Button></div>
    <p className="sub">当前岗位未授权查看千川日报和吉客云销售明细。</p></section>
   </div>):scopeWarning&&(page==='ads'||page==='finance')?scopeWarning:page==='ads'?<Ads {...props} directory={directory} update={vals=>setDirectory(old=>({...old,...vals}))} rates={rates} setRates={setRates} range={range} setRange={setRange}/>:page==='trade'?<Trade key={index.current} {...business} memory={memory.current}/>:<Finance {...business} openSettings={()=>open('settings')}/>}</main>
  </div>
  <nav className="nav-mobile" aria-label="主导航">{menu}</nav>
  {(overlay==='find'||overlay.startsWith('pick-'))&&<Finder key={overlay} pick={overlay.startsWith('pick-')?overlay.slice(5):''} {...{go,close,last,day,adAccess,stock}}/>}
  {overlay==='contracts'&&session.can_manage_contracts&&<ContractPanel close={()=>open('settings')}/>}
  {overlay==='settings'&&<Preferences {...{close,session,open}}/>}
  {['helper','feishu','model'].includes(overlay)&&
    <EmployeeAssistant initial={overlay} {...{day,session,close,last}}>
      <QuickLookup {...{day,go,last,adAccess}}/>
    </EmployeeAssistant>}
  {message&&<div className="toast" role="status">{message}</div>}
 </>
}
