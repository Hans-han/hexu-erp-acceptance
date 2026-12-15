import React,{useEffect,useRef,useState} from 'react'
import {Chart,LineController,LineElement,PointElement,LinearScale,CategoryScale,Filler,Tooltip} from 'chart.js'
import {IconArrowUpRight,IconArrowDownRight,IconChevronRight,IconArrowRight,IconChartLine,IconUsers,IconShoppingBag,IconBox,IconCalendarPlus,IconClockDollar,IconPackageOff,IconCalendarMonth,IconCircleCheck} from '@tabler/icons-react'
import {idsOf,allIds,accountList,cost,growth,period,dates,mtd} from './reporting.js'
import {ledgerRows} from './ledger.js'
import {clients,shift,spend,FIRST_DAY} from './model.js'
import {stockSnapshot,ORDERS} from './Trade.jsx'
import {money,number,Button,DayPick,Tag,shortDate} from './ui.jsx'
import './overview.css'
Chart.register(LineController,LineElement,PointElement,LinearScale,CategoryScale,Filler,Tooltip)
export function Change({value}){
 if(!Number.isFinite(value))return <span className="muted">—</span>
 const Symbol=value>=0?IconArrowUpRight:IconArrowDownRight
 return <span className={'delta '+(value>0?'rise':value<0?'fall':'flat')}>{value!==0&&<Symbol size={14} stroke={2.2} aria-label={value>0?'上升':'下降'}/>}{Math.abs(value).toFixed(1)}%</span>
}
export function Trend({ids,day,onDate,compact=false}){
 const el=useRef(null),[n,setN]=useState(7),[details,setDetails]=useState(false)
 const days=dates(day,n).filter(d=>d>=FIRST_DAY),compare=days.map(d=>shift(d,-n)),prior=compare.map(d=>cost(ids,d)),current=days.map(d=>cost(ids,d))
 const sum=current.reduce((a,b)=>a+b,0),past=prior.includes(null)?null:prior.reduce((a,b)=>a+b,0)
 const key=ids.join('|')
 useEffect(()=>{
   if(details||!el.current)return
   const data=[...current,...prior].filter(x=>x!=null)
   const max=Math.max(...data), min=Math.min(...data)
   const axisMin=max&&min>max*.52?Math.floor(min*.87/100000)*100000:0
   const instance=new Chart(el.current,{
    type:'line',data:{labels:days.map(shortDate),datasets:[
     {label:'本期',data:current,pointBackgroundColor:'#fff',pointBorderWidth:2,pointRadius:n===7?3.5:2,pointHoverRadius:5,borderColor:'#13755f',backgroundColor:'#ebf6ef',borderWidth:2.5,tension:.29,fill:'origin',order:2},
     {label:'上期',data:prior,borderColor:'#9cafa8',borderWidth:1.65,borderDash:[5,4],pointRadius:0,pointHoverRadius:4,pointBackgroundColor:'#90aaa1',tension:.26,order:1}
    ]},
    options:{maintainAspectRatio:false,responsive:true,animation:false,layout:{padding:{right:10,top:6}},interaction:{mode:'index',intersect:false},
     onClick:(_,hits)=>{if(onDate&&hits.length)onDate(days[hits[0].index])},onHover:(e,hits)=>{if(onDate&&e.native?.target)e.native.target.style.cursor=hits.length?'pointer':'default'},
     plugins:{tooltip:{backgroundColor:'#113d34',usePointStyle:true,padding:12,cornerRadius:7,displayColors:false,bodyFont:{size:13},itemSort:(a,b)=>a.datasetIndex-b.datasetIndex,callbacks:{
       title:items=>'全域消耗',label:t=>(t.datasetIndex===0?'本期 ':'上期 ')+shortDate((t.datasetIndex===0?days:compare)[t.dataIndex])+'    '+money(t.raw)
     }}},
     scales:{x:{grid:{display:false},border:{display:false},ticks:{color:'#71847e',padding:7,font:{size:11},autoSkip:true,maxTicksLimit:n===7?7:8,maxRotation:0}},y:{min:axisMin,suggestedMax:max?max*1.035:100,grid:{color:'#e7eeea',drawTicks:false},border:{display:false,dash:[3,3]},ticks:{maxTicksLimit:5,padding:9,color:'#748780',font:{size:11},callback:v=>v>=1000000?+(v/1000000).toFixed(2)+'万':number(v/100)}}}
    }})
   return ()=>instance.destroy()
 },[day,n,key,details,compact])
 return <section className="panel trend">
  <div className="panel-head"><h2>全域消耗趋势</h2><div className="row"><div className="seg">{[7,14].map(x=><button key={x} aria-pressed={n===x} onClick={()=>setN(x)}>近 {x} 天</button>)}</div></div></div>
  <div className="chart-info"><span>本期 <b>{money(sum)}</b></span><span className="prior">上期 <b>{money(past)}</b></span><button onClick={()=>setDetails(!details)}>{details?'看趋势图':'看明细'}</button></div>
  {details?<div className="trend-rows table-wrap"><table><thead><tr><th>日期</th><th className="num">当日消耗</th><th className="num">{n} 天前</th></tr></thead><tbody>{days.map((d,i)=><tr key={d}><td>{onDate?<Button kind="link" onClick={()=>onDate(d)}>{shortDate(d)}</Button>:shortDate(d)}</td><td className="num">{money(current[i])}</td><td className="num">{money(prior[i])}</td></tr>)}</tbody></table></div>:<div className="chart-wrap"><canvas role="img" aria-label={'最近'+days.length+'天全域消耗趋势，点击看明细可查逐日金额'} ref={el}/></div>}
  {days.length<n&&<div className="chart-caption">此区间仅含 {days.length} 天样例</div>}
 </section>
}
export function ClientName({client,onClick}){return <button className="client-name" onClick={onClick}><span className={'client-logo '+client.id}>{client.name[0]}</span><span>{client.name}</span></button>}
export const clientRoute=(c,view='daily',account='')=>({page:'ads',client:c.id,account,view})
export function SummaryTable({day,go,list=clients,compact=false}){
 const ranked=list.map(c=>({c,ids:idsOf(c),today:cost(idsOf(c),day),previous:cost(idsOf(c),shift(day,-1)),week:period(idsOf(c),day)})).sort((a,b)=>b.today-a.today)
 return <div className="table-wrap summary-table"><table><thead><tr><th>客户名称</th><th className="optional">账户数</th><th className="num">当日消耗</th><th className="num">较前日</th><th className="num optional">本月累计</th><th className="num secondary-col">近 7 天返点试算</th><th className="num">操作</th></tr></thead>
 <tbody>{ranked.slice(0,compact?5:undefined).map(({c,ids,today,previous,week})=><tr key={c.id}><td><ClientName client={c} onClick={()=>go(clientRoute(c))}/></td><td className="optional muted">{ids.length} 户</td><td className="num"><b>{money(today)}</b></td><td className="num"><Change value={growth(today,previous)}/></td><td className="num optional">{money(mtd(ids,day))}</td><td className="num secondary-col">{week.missing?'缺少日报':week.zeroBase?'两种试算':money(week.bonus)}</td>
 <td className="num"><span className="action-pair"><Button kind="link" onClick={()=>go(clientRoute(c))}>日耗</Button><Button kind="link" onClick={()=>go({...clientRoute(c,'rebate'),rebatePeriod:'weekly'})}>返点</Button></span></td></tr>)}</tbody></table>
 {!ranked.length&&<p className="empty">未找到客户，请换个关键词。</p>}</div>
}
function Metric({label,icon:Icon,tone,value,note,onClick}){
 return <button className="metric" onClick={onClick}><div><span className={'metric-icon '+tone}><Icon size={17}/></span>{label}<IconChevronRight className="mchev" size={15}/></div><strong>{value}</strong><span className="note">{note}</span></button>
}
function ResumeClient({last,day,go}){
 const client=clients.find(c=>c.id===last.client)
 const ids=last.account?[last.account]:idsOf(client)
 const report=period(ids,day)
 const known=ORDERS.some(o=>o.clientId===client.id && o.date<=day)
 return <div className="resume-client">
  <strong>{client.name} · {last.account?'尾号 '+last.account.slice(-4):'全部账户'}</strong>
  <Button kind="link" onClick={()=>go({...last,view:'daily'})}>日耗 {money(cost(ids,day))}</Button>
  <Button kind="link" onClick={()=>go({...last,view:'rebate',rebatePeriod:'weekly'})}>七天返点 {report.missing?'缺少日报':report.zeroBase?'两种试算':money(report.bonus)}</Button>
  {known&&<Button kind="link" onClick={()=>go({page:'trade',view:'orders'})}>客户订单</Button>}
  <Button kind="link" onClick={()=>go({page:'finance',view:'receive'})}>客户应收 <IconArrowRight size={15}/></Button>
 </div>
}
export function Overview({day,setDay,go,last}){
 const amount=cost(allIds,day),before=cost(allIds,shift(day,-1)),paused=allIds.filter(id=>spend(id,day)===0)
 const listed=ORDERS.filter(o=>o.date<=day), valid=listed.filter(o=>o.status!=='已取消')
 const products=stockSnapshot(), empty=products.find(p=>p.available===0)
 const due=ledgerRows('receive',day).filter(r=>r.state==='已逾期')
 const newAccount=accountList.find(a=>{const r=period([a.id],day);return r.zeroBase&&r.total>0})
 const tasks=[]
 if(due.length) tasks.push([IconClockDollar,'amber','跟进逾期应收',
   (due.length===1?due[0].name:due.length+' 笔')+' · '+money(due.reduce((n,r)=>n+r.left,0)),
   {page:'finance',view:'receive',clientId:due.length===1?due[0].clientId:null,q:due.length===1?due[0].name:'',status:'已逾期'}])
 if(empty) tasks.push([IconPackageOff,'red','核对缺货商品',empty.name+' · 当前可用 0 件',{page:'trade',view:'stock',q:empty.sku}])
 if(newAccount) tasks.push([IconCalendarMonth,'green','核对新户返点',newAccount.client.name+' · 参照期无消耗',
   {...clientRoute(newAccount.client,'rebate',newAccount.id),rebatePeriod:'weekly'}])
 return <div className="stack overview">
 <div className="page-heading"><h1>经营工作台</h1><div className="row"><span className="muted sub">数据截至</span><DayPick day={day} setDay={setDay}/></div></div>
 {last&&<ResumeClient {...{last,day,go}}/>}
 <div className="panel metrics" aria-label="全部客户汇总">
  <Metric icon={IconChartLine} tone="green" label={last?"全部客户消耗":"当日全域消耗"} value={money(amount)} note={<>较前日 <Change value={growth(amount,before)}/></>} onClick={()=>go({page:'ads',view:'accounts'})}/>
  <Metric icon={IconUsers} tone="blue" label="投放客户" value={<>{clients.length}<small> 家</small></>} note={<>{allIds.length-paused.length} / {allIds.length} 户有消耗</>} onClick={()=>go({page:'ads'})}/>
  <Metric icon={IconShoppingBag} tone="sand" label={last?"订单总数（全部）":"订单总数"} value={listed.length||'—'} note={listed.length?'含取消 · 有效 '+valid.length+' 单':'无订单样例'} onClick={()=>go({page:'trade',view:'orders',q:''})}/>
  <Metric icon={IconBox} tone="purple" label="当前可用库存" value={<>{number(products.reduce((a,b)=>a+b.available,0))}<small> 件</small></>} note={<>共 {products.length} 种商品 · {new Set(products.flatMap(p=>p.warehouses.map(w=>w.name))).size} 仓</>} onClick={()=>go({page:'trade',view:'stock'})}/>
 </div>
 <div className="dash-layout"><Trend day={day} ids={allIds} onDate={d=>go({page:'ads'},d)}/>
 <section className="panel todos"><div className="panel-head"><h2>待办事项 <span className="count">{tasks.length}</span></h2><span className="sub">{shortDate(day)}</span></div>
 {tasks.map(([Icon,color,title,note,route])=><button key={title} onClick={()=>go(route)}><span className={'todo-icon '+color}><Icon size={19}/></span><span><b>{title}</b><small>{note}</small></span><IconChevronRight className="todo-arrow" size={16}/></button>)}</section></div>
 <section className="panel"><div className="panel-head"><h2>客户投放排行</h2><Button kind="link" onClick={()=>go({page:'ads'})}>全部 {clients.length} 家客户 <IconArrowRight size={16}/></Button></div>
 <SummaryTable compact day={day} go={go}/></section></div>
}
