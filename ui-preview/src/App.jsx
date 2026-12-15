import React,{useEffect,useLayoutEffect,useRef,useState} from 'react'
import {IconLayoutDashboard,IconUsers,IconPackages,IconReceipt,IconSearch,IconSettings,IconChevronDown,IconClock,IconCheck,IconCalendarPlus,IconCalculator,IconBuildingWarehouse,IconDeviceDesktop,IconArrowRight,IconSpeakerphone,IconFileInvoice,IconArrowUpRight,IconPackage,IconSparkles,IconAdjustments,IconLayoutSidebarLeftCollapse,IconCalendarMonth,IconChartBar} from '@tabler/icons-react'
import {clients,LAST_DAY,shift,spend} from './model.js'
import {Overview,clientRoute} from './Overview.jsx'
import {accountList} from './reporting.js'
import {adTarget,nextScope} from './viewScope.js'
import {Ads} from './Ads.jsx'
import {Trade,stockSnapshot,ORDERS,subscribeStock} from './Trade.jsx'
import {Finance} from './Finance.jsx'
import {Button,Tag,Modal,Drawer,Close,DayPick,money} from './ui.jsx'
import './shell.css'

const nav=[['home','工作台',IconLayoutDashboard],['ads','客户与广告',IconUsers],['trade','分销',IconPackages],['finance','财务',IconReceipt]]
const initial={page:'home'}, defaultAd=clientRoute(clients[0],'daily',clients[0].accounts[0].id)
const directoryDefault={q:'',activeOnly:false,open:[]}
const pages=[
 ['工作台','经营概览 待办 作业看板',initial],
 ['客户清单','广告 客户与广告 代理经营',{page:'ads'}],
 ['投放账户','消耗与余额 日耗核对 千川',{page:'ads',view:'accounts'}],
 ['开团管理','排期 认领 日历',{page:'trade',view:'groups'}],
 ['订单明细','销售 销售单',{page:'trade',view:'orders'}],
 ['商品与库存','商品资料 仓库 货号 分仓 库存管理',{page:'trade',view:'stock'}],
 ['客户应收','应收应付 台账 财务 逾期',{page:'finance',view:'receive'}],
 ['品牌应付','应付原单 品牌原单对账',{page:'finance',view:'pay'}],
 ['客户资金','预存 垫款回款',{page:'finance',view:'funds'}]
]
const titleOf=r=>r.page==='ads'&&r.client?clients.find(c=>c.id===r.client)?.name+' · '+({daily:'日耗',rebate:'返点',month:'月度核对'})[r.view]:pages.find(([a,b,p])=>p.page===r.page&&p.view===r.view)?.[0]||nav.find(([k])=>k===r.page)?.[1]
const Mark=()=> <span className="brand-mark" aria-hidden="true"><i/><i/><i/></span>
function Finder({go,close,role,last,recent,day,pick}){
 const [q,query]=useState(''),[idx,select]=useState(0)
 const term=q.toLowerCase().trim().replace(/[\s，,]/g,''),options=[]
 function add(group,icon,label,detail,r,tag='',words=''){
  if(!term||[label,group==='功能页面'?'':detail,words].join('').replace(/[\s，,]/g,'').toLowerCase().includes(term))options.push({group,icon,label,detail,r,tag})
 }
 const client=clients.find(c=>c.id===last?.client)
 const meta=client?client.name+(last.account?' · '+last.account.slice(-4):' · 全部账户'):'选择客户或账户'
 const target=view=>last?{...last,view}:{pick:view}
 const orders=ORDERS.filter(o=>o.date<=day)
 if(pick){
  clients.forEach(c=>add('客户合计',IconUsers,c.name,c.industry+' · 全部账户',clientRoute(c,pick),'全部账户'))
  accountList.forEach(a=>add('单个投放账户',IconSpeakerphone,a.name,a.client.name+' · '+a.id,clientRoute(a.client,pick,a.id),money(spend(a.id,day))))
 }else{
 if(!term){
  for(const r of recent.filter(r=>!ORDERS.some(o=>o.no===r.q&&o.date>day)).slice(0,4))add('最近使用',IconClock,titleOf(r),r.account?'尾号 '+r.account.slice(-4):r.q,r,'打开')
  add('快速查找',IconSpeakerphone,'山野自营旗舰店','示例账户 · 尾号 3128',defaultAd,'日耗明细')
  add('快速查找',IconPackage,'晚樱修护精华液','HX-2604 · 2 个仓库',{page:'trade',view:'stock',q:'HX-2604'},'查看库存')
  if(orders.length)add('快速查找',IconFileInvoice,orders[0].no,orders[0].name,{page:'trade',view:'orders',q:orders[0].no},'订单明细')
 }else{
  clients.forEach(c=>add('客户',IconUsers,c.name,c.industry+' · '+c.accounts.length+' 个账户',clientRoute(c),'查看客户'))
  accountList.forEach(a=>add('投放账户',IconSpeakerphone,a.name,a.client.name+' · '+a.id,clientRoute(a.client,'daily',a.id),money(spend(a.id,day))))
  stockSnapshot().forEach(p=>add('商品',IconPackage,p.name,p.sku+' · '+p.spec,{page:'trade',view:'stock',q:p.sku},'可用 '+p.available+' 件'))
 }
 add('功能页面',IconCalculator,'返点试算',meta,target('rebate'),'核算','利润 政策')
 if(term){
  add('功能页面',IconChartBar,'日耗明细',meta,target('daily'),'查看','千川日耗核对')
  add('功能页面',IconCalendarMonth,'月度核对',meta,target('month'),'查看','月结 月账单')
  for(const [label,words,r] of pages)add('功能页面',IconArrowUpRight,label,'',r,'打开',words+(r.view==='funds'&&role==='finance'?' 授信':''))
  orders.forEach(o=>add('销售订单',IconFileInvoice,o.no,o.company+' · '+o.name,{page:'trade',view:'orders',q:o.no},o.status,o.sku))
 }
 }
 const ref=useRef()
 useEffect(()=>{ref.current?.querySelector('.chosen')?.scrollIntoView({block:'nearest'})},[idx,q])
 function key(e){
  if(e.nativeEvent.isComposing)return
  if(e.key==='Escape'){e.preventDefault();close();return}
  if(!options.length)return
  if(e.key==='Enter'){e.preventDefault();go(options[idx].r)}
  if(['ArrowUp','ArrowDown'].includes(e.key)){e.preventDefault();select((idx+(e.key==='ArrowUp'?-1:1)+options.length)%options.length)}
 }
 return <Modal onClose={close} title={pick?"选择客户或账户":"全局搜索"}>
  <div className="query-top"><IconSearch size={21}/><input type="search" aria-label="全局搜索" value={q} onKeyDown={key} placeholder={pick?'选择客户或账户 · 输入名称或尾号':'搜索客户、账户、订单、商品或功能'} onChange={e=>{query(e.target.value);select(0)}}/><Close onClick={close}/></div>
  <div className="choices" ref={ref}>
   {options.map(({group,icon:Icon,label,detail,r,tag},i)=><React.Fragment key={i}>{group!==options[i-1]?.group&&<div className="option-label">{group}</div>}
    <button className={'option '+(idx===i?'chosen':'')} onClick={()=>go(r)}><Icon size={19}/><span className="name">{label}{detail&&<small>{detail}</small>}</span><span className="hint">{tag}</span><IconArrowRight size={15}/></button>
   </React.Fragment>)}
   {!options.length&&<p className="empty">{pick?'暂无匹配的客户或账户。':'没有匹配项。试试“3128”“HX-2604”或“返点”。'}</p>}
  </div>
  <div className="query-foot">↑ ↓ 选择　 ↵ 打开　 Esc 关闭</div>
 </Modal>
}
function Preferences({role,setRole,close,go,open,clear}){
 return <Drawer title="预览设置" subtitle="示例数据仅用于体验，刷新后复原" onClose={close} footer={<><Button onClick={clear}>重置预览</Button><Button kind="primary" onClick={close}>完成</Button></>}>
  <div className="stack extras">
   <div><h3>模拟岗位</h3><p className="sub">切换后可在“财务 → 客户资金”对比授信列。</p></div>
   <div className="switch-role">{[['ops','开团编辑','可建团次草稿，授信隐藏'],['finance','财务','可查授信与资金明细']].map(([k,l,desc])=><button key={k} aria-pressed={role===k} onClick={()=>setRole(k)}><span>{l}<small>{desc}</small></span>{role===k&&<IconCheck size={19}/>}</button>)}</div>
   <div className="explore"><h3>独立交互预览</h3><p>客户、账户与金额均为虚构示例，不读写正式账套。广告数据截至 12 月 14 日，销售单覆盖 12 月 8 日至 14 日。试算、草稿、预占、模拟锁定和发货只在当前页面有效，刷新后清空。</p>
   <Button kind="link" onClick={()=>open('helper')}><IconSparkles size={16}/>体验业务助手 <IconArrowRight size={15}/></Button></div>
   <div><h3>系统管理</h3><p className="sub">以下仅展示入口位置，预览不连接外部服务。</p>
    {[['平台连接与数据任务','千川与吉客云同步记录、失败原因和重试入口。'],['账号与岗位','岗位分配、权限与密码管理。'],['手机与飞书','移动端入口、飞书连接及日报设置。']].map(([l,d])=><details className="setting-info" key={l}><summary>{l}</summary><p>{d}</p></details>)}</div>
  </div>
 </Drawer>
}
function Helper({day,go,close,last}){
 const [date,setDate]=useState(day),[text,change]=useState(last?.account?.slice(-4)||clients.find(c=>c.id===last?.client)?.name||'')
 const q=text.trim().toLowerCase(),rows=accountList.filter(a=>q&&(a.id+a.name+a.client.name).toLowerCase().includes(q)),products=stockSnapshot().filter(p=>q&&(p.sku+p.name).toLowerCase().includes(q))
 return <Drawer title="业务助手" subtitle="示例查询 · 未接入 AI" onClose={close}><div className="stack extras">
 <div className="between"><h3>查询日期</h3><DayPick day={date} setDay={setDate}/></div>
 <input aria-label="助手查询" type="search" placeholder="输入客户、账户尾号或货号" value={text} onChange={e=>change(e.target.value)}/>
 <div className="row">{['3128','山野','HX-2604'].map(v=><Button kind="soft" key={v} onClick={()=>change(v)}>{v}</Button>)}</div>
 {rows.length>0&&<div className="panel"><div className="panel-head"><h3>千川全域消耗</h3><small>{date}</small></div>
 <div className="table-wrap"><table><thead><tr><th>投放账户</th><th className="num">当日消耗</th></tr></thead><tbody>{rows.map(a=><tr key={a.id}><td><Button kind="link" onClick={()=>go(clientRoute(a.client,'daily',a.id),date)}>{a.name} · {a.id.slice(-4)}</Button></td><td className="num">{money(spend(a.id,date))}</td></tr>)}</tbody></table></div></div>}
 {products.map(p=><div className="panel" key={p.sku}><div className="panel-head"><h3>{p.name}</h3><small>当前库存</small></div><div className="table-wrap"><table><thead><tr><th>仓库</th><th className="num">可用数量</th></tr></thead><tbody>{p.warehouses.map(w=><tr key={w.name}><td>{w.name}</td><td className="num">{w.available} 件</td></tr>)}</tbody></table></div><div className="panel-body"><Button kind="link" onClick={()=>go({page:'trade',view:'stock',q:p.sku})}>核对分仓库存 <IconArrowRight size={16}/></Button></div></div>)}
 {!products.length&&!rows.length&&<p className="empty">请输入账户尾号、客户或商品名查询。</p>}
 </div></Drawer>
}
function Shell(){
 const [scope,setScope]=useState({route:initial,day:LAST_DAY,range:null,last:null})
 const {route,day,range}=scope, last=adTarget(route,scope.last)
 const [overlay,open]=useState(''),[role,switchRole]=useState('ops'),[recent,setRecent]=useState([])
 const [directory,setDirectory]=useState(directoryDefault),[rates,setRates]=useState({}),[message,say]=useState('')
 const [,refreshStock]=useState(0)
 useEffect(()=>subscribeStock(()=>refreshStock(n=>n+1)),[])
 const timer=useRef(),close=()=>open(''),page=route.page
 const scopeClient=clients.find(c=>c.id===last?.client)?.name||''
 function toast(msg){clearTimeout(timer.current);say(msg);timer.current=setTimeout(()=>say(''),2800)}
 function setDay(d){setScope(old=>nextScope(old,old.route,d))}
 function setRange(value){setScope(old=>({...old,range:value}))}
 function clearClient(){setScope(old=>({...old,last:null,range:null}))}
 // Keep the *current* entry synchronized too, so Back/Forward restore edits made in place.
 useLayoutEffect(()=>{history.replaceState({hexu:true,scope,y:scrollY},'')},[scope])
 useEffect(()=>{
  history.scrollRestoration='manual'
  function keys(e){if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'&&!document.querySelector('dialog[open]')){e.preventDefault();open('find')}}
  function pop(e){if(e.state?.hexu && e.state.scope){
   close();setScope(e.state.scope)
   requestAnimationFrame(()=>window.scrollTo(0,e.state.y||0))
  }}
  window.addEventListener('keydown',keys);window.addEventListener('popstate',pop)
  return ()=>{window.removeEventListener('keydown',keys);window.removeEventListener('popstate',pop);clearTimeout(timer.current)}
 },[])
 function go(r,d){
  if(r.pick){open('pick-'+r.pick);return}
  if(r.page==='ads'&&!r.client && page!=='ads')setDirectory(directoryDefault)
  const next=nextScope(scope,r,d)
  // Explicit document and dashboard links have their own scope.
  const order=r.page==='trade'&&r.view==='orders'&&ORDERS.find(o=>o.no===r.q)
  if(order && order.date>next.day){toast('订单晚于截止日，请先调整业务日期');return}
  if(order || r.page==='finance'&&r.q){
   const id=order?.clientId||r.clientId
   const company=clients.find(c=>id?c.id===id:c.name===r.q)
   if(company && company.id!==last?.client) next.last=clientRoute(company)
  }
  if(r.q==='' && (r.page==='finance'||r.view==='orders')) next.last=null
  close()
  history.replaceState({hexu:true,scope,y:scrollY},'')
  history.pushState({hexu:true,scope:next,y:0},'')
  if(r.page!=='home'){
   const {newDraft,restore,scroll,...recentRoute}=next.route
   setRecent(old=>[recentRoute,...old.filter(v=>!(v.page===r.page&&v.view===r.view&&v.client===r.client&&v.account===r.account))].slice(0,4))
  }
  setScope(next);window.scrollTo(0,0)
 }
 useLayoutEffect(()=>{if(route.restore)window.scrollTo(0,route.restore)},[route])
 function primary(r){if(r.page==='ads')setDirectory(directoryDefault);go(r)}
 const props={route,go,day,setDay,role,toast,last,scopeClient,clearClient,onPlanChange:()=>refreshStock(n=>n+1)}
 const menu=nav.map(([key,label,Icon])=><button key={key} aria-current={page===key?'page':undefined} className={'rail-btn '+(page===key?'on':'')} onClick={()=>primary({page:key})}><Icon size={19}/>{label}</button>)
 function setRole(key){switchRole(key);setRecent([])}
 return <>
  <aside className="rail" aria-label="主导航">
   <button className="brand-ux" onClick={()=>go(initial)}><Mark/><strong>禾序</strong><small>ERP</small></button>
   <div className="rail-group"><span className="rail-label">工作空间</span>{menu}</div>
   <div className="rail-group"><span className="rail-label">常用操作</span>
    <button className="rail-btn" onClick={()=>go(last?{...last,view:'rebate'}:{pick:'rebate'})}><IconCalculator size={19}/>返点试算</button>
    <button className="rail-btn" onClick={()=>go({page:'trade',view:'groups',newDraft:Date.now()})}><IconCalendarPlus size={19}/>新建团次</button>
    <button className="rail-btn" onClick={()=>go({page:'trade',view:'stock'})}><IconBuildingWarehouse size={19}/>查库存</button>
   </div>
   <div className="rail-bottom">
    <button className="rail-btn" onClick={()=>open('helper')}><IconSparkles size={19}/>业务助手</button>
    <button className="rail-btn" onClick={()=>open('settings')}><IconSettings size={19}/>设置</button>
    <button className="rail-user" onClick={()=>open('settings')}><span className="avatar">{role==='ops'?'预':'财'}</span><span>{role==='ops'?'preview':'finance'}<small>{role==='ops'?'开团编辑':'财务'}</small></span><IconChevronDown size={15}/></button>
   </div>
  </aside>
  <div className="frame">
   <header className="bar">
    <button className="mobile-menu" aria-label="返回工作台" onClick={()=>go(initial)}><Mark/><strong>禾序</strong></button>
    <button className="finder" aria-label="全局搜索" onClick={()=>open('find')}><IconSearch size={17}/><span>搜索客户、账户、订单或商品</span><kbd>⌘ K</kbd></button>
    {last&&!route.client&&<div className="scope-chip">
     <button aria-label="返回当前客户" onClick={()=>go(last)}>{scopeClient} · {last.account?last.account.slice(-4):'全部账户'}</button>
     <button aria-label="清除当前客户" onClick={clearClient}>×</button>
    </div>}
    <div className="bar-tools"><button className="mode-info" onClick={()=>open('settings')}><IconDeviceDesktop size={15}/>示例数据<span className="wide">· 交互预览</span></button><time dateTime={day}>截至 {day.slice(5).replace('-','/')}</time>
    <button className="only-mobile icon-btn" aria-label="设置" onClick={()=>open('settings')}><IconSettings size={19}/></button></div>
   </header>
   <main>{page==='home'?<Overview {...props}/>:page==='ads'?<Ads {...props} directory={directory} update={vals=>setDirectory(old=>({...old,...vals}))} rates={rates} setRates={setRates} range={range} setRange={setRange}/>:page==='trade'?<Trade {...props}/>:<Finance {...props}/>}</main>
  </div>
  <nav className="nav-mobile" aria-label="主导航">{menu}</nav>
  {(overlay==='find'||overlay.startsWith('pick-'))&&<Finder key={overlay} pick={overlay.startsWith('pick-')?overlay.slice(5):''} {...{go,close,role,last,day,recent}}/>}
  {overlay==='settings'&&<Preferences {...{close,role,setRole,go,open}} clear={()=>location.reload()}/>}
  {overlay==='helper'&&<Helper {...{day,go,close,last}}/>}
  {message&&<div className="toast" role="status">{message}</div>}
 </>
}
export function App(){return <Shell/>}
