import React,{useEffect,useRef,useState} from 'react'
import {Chart,LineController,LineElement,PointElement,LinearScale,CategoryScale,Filler,Tooltip} from 'chart.js'
import {IconArrowUpRight,IconArrowDownRight,IconChevronRight,IconArrowRight,IconChartLine,IconUsers,IconShoppingBag,IconBox,IconCalendarPlus,IconClockDollar,IconPackageOff,IconCalendarMonth,IconCircleCheck} from '@tabler/icons-react'
import {clients,shift,spend,calc,LAST_DAY,FIRST_DAY} from './model.js'
import {PRODUCTS,ORDERS} from './Trade.jsx'
import {money,number,Button,DayPick,Tag,shortDate} from './ui.jsx'
import './overview.css'
Chart.register(LineController,LineElement,PointElement,LinearScale,CategoryScale,Filler,Tooltip)
export const idsOf=c=>c.accounts.map(a=>a.id)
export const allIds=clients.flatMap(idsOf)
export const cost=(ids,day)=>day<FIRST_DAY||day>LAST_DAY?null:ids.reduce((n,id)=>n+spend(id,day),0)
export const growth=(n,b)=>b&&n!=null?100*(n/b-1):null
export const period=(ids,day,n=7)=>calc(ids,shift(day,1-n),day,shift(day,1-2*n),shift(day,-n))
export const monthStart=day=>day.slice(0,8)+'01'
export const dates=(day,n)=>Array.from({length:n},(_,i)=>shift(day,i+1-n))
export const mtd=(ids,day)=>dates(day,Number(day.slice(-2))).reduce((s,d)=>s+cost(ids,d),0)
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
 const ranked=list.map(c=>({c,ids:idsOf(c),today:cost(idsOf(c),day),previous:cost(idsOf(c),shift(day,-1))})).sort((a,b)=>b.today-a.today)
 return <div className="table-wrap summary-table"><table><thead><tr><th>客户名称</th><th className="optional">账户数</th><th className="num">当日消耗</th><th className="num">较前日</th><th className="num optional">本月累计</th><th className="num secondary-col">近 7 天返点试算</th><th className="num">操作</th></tr></thead>
 <tbody>{ranked.slice(0,compact?5:undefined).map(({c,ids,today,previous})=><tr key={c.id}><td><ClientName client={c} onClick={()=>go(clientRoute(c))}/></td><td className="optional muted">{ids.length} 户</td><td className="num"><b>{money(today)}</b></td><td className="num"><Change value={growth(today,previous)}/></td><td className="num optional">{money(mtd(ids,day))}</td><td className="num secondary-col">{money(period(ids,day).bonus)}</td>
 <td className="num"><span className="action-pair"><Button kind="link" onClick={()=>go(clientRoute(c))}>日耗</Button><Button kind="link" onClick={()=>go(clientRoute(c,'rebate'))}>返点</Button></span></td></tr>)}</tbody></table>
 {!ranked.length&&<p className="empty">未找到客户，请换个关键词。</p>}</div>
}
function Metric({label,icon:Icon,tone,value,note,onClick}){
 return <button className="metric" onClick={onClick}><div><span className={'metric-icon '+tone}><Icon size={17}/></span>{label}<IconChevronRight className="mchev" size={15}/></div><strong>{value}</strong><span className="note">{note}</span></button>
}
export function Overview({day,setDay,go}){
 const amount=cost(allIds,day),before=cost(allIds,shift(day,-1)),paused=allIds.filter(id=>spend(id,day)===0)
 const listed=ORDERS.filter(o=>o.date<=day), done=listed.filter(o=>o.status==='已完成')
 const tasks=[
 [IconClockDollar,'amber','跟进逾期应收','山野研究所 · ¥3,280.00',{page:'finance',view:'receive',q:'山野研究所',status:'已逾期'}],
 [IconPackageOff,'red','核对缺货商品','白茶木质香沐浴露 · 可用 0 件',{page:'trade',view:'stock',q:'HX-2606'}],
 [IconCalendarMonth,'green','核对新户返点','拾光文具 · 参照期无消耗',clientRoute(clients[7],'rebate',clients[7].accounts[1].id)]]
 return <div className="stack overview">
 <div className="page-heading"><h1>经营工作台</h1><div className="row"><span className="muted sub">数据截至</span><DayPick day={day} setDay={setDay}/></div></div>
 <div className="panel metrics">
  <Metric icon={IconChartLine} tone="green" label="当日全域消耗" value={money(amount)} note={<>较前日 <Change value={growth(amount,before)}/></>} onClick={()=>go({page:'ads',view:'accounts'})}/>
  <Metric icon={IconUsers} tone="blue" label="投放客户" value={<>{clients.length}<small> 家</small></>} note={<>{allIds.length-paused.length} / {allIds.length} 户有消耗</>} onClick={()=>go({page:'ads'})}/>
  <Metric icon={IconShoppingBag} tone="sand" label="订单总数" value={listed.length||'—'} note={listed.length?'12/08 起 · 已完成 '+done.length+' 单':'无订单样例'} onClick={()=>go({page:'trade',view:'orders',until:day})}/>
  <Metric icon={IconBox} tone="purple" label="当前可用库存" value={<>{number(PRODUCTS.reduce((a,b)=>a+b.available,0))}<small> 件</small></>} note={<>共 {PRODUCTS.length} 种商品 · 2 仓</>} onClick={()=>go({page:'trade',view:'stock'})}/>
 </div>
 <div className="dash-layout"><Trend day={day} ids={allIds} onDate={d=>go({page:'ads'},d)}/>
 <section className="panel todos"><div className="panel-head"><h2>今日待办 <span className="count">{tasks.length}</span></h2><span className="sub">12 月 15 日</span></div>
 {tasks.map(([Icon,color,title,note,route])=><button key={title} onClick={()=>go(route,LAST_DAY)}><span className={'todo-icon '+color}><Icon size={19}/></span><span><b>{title}</b><small>{note}</small></span><IconChevronRight className="todo-arrow" size={16}/></button>)}</section></div>
 <section className="panel"><div className="panel-head"><h2>客户投放排行</h2><Button kind="link" onClick={()=>go({page:'ads'})}>全部 {clients.length} 家客户 <IconArrowRight size={16}/></Button></div>
 <SummaryTable compact day={day} go={go}/></section></div>
}
