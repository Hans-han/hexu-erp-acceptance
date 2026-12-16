import React,{useEffect,useRef,useState} from 'react'
import {Chart,LineController,LineElement,PointElement,LinearScale,CategoryScale,Filler,Tooltip} from 'chart.js'
import {IconArrowUpRight,IconArrowDownRight,IconChevronRight,IconArrowRight,IconChartLine,IconUsers,IconShoppingBag,IconBox,IconCalendarPlus,IconClockDollar,IconPackageOff,IconCalendarMonth,IconCircleCheck} from '@tabler/icons-react'
import {idsOf,allIds,accountList,cost,growth,period,dates,mtd} from './reporting.js'
import {LiveIndicators} from './LiveIndicators.jsx'
import {clients,shift,spend,FIRST_DAY} from './model.js'
import {coverage} from './liveModel.js'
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
 const total=rows=>rows.length===n&&rows.every(Number.isSafeInteger)?rows.reduce((a,b)=>a+b,0):null
 const sum=total(current),past=total(prior)
 const key=ids===allIds?'all':ids.fixed?'fixed:'+ids.companyId+':'+ids.join('|'):ids.companyId?'company:'+ids.companyId:'accounts:'+ids.join('|')
 useEffect(()=>{
   if(details||!el.current)return
   const data=[...current,...prior].filter(x=>x!=null)
   const max=data.length?Math.max(...data):0, min=data.length?Math.min(...data):0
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
  {days.length<n&&<div className="chart-caption">可查范围内仅覆盖 {days.length} 天，不补零</div>}
 </section>
}
export function ClientName({client,onClick}){return <button className="client-name" onClick={onClick}><span className={'client-logo '+client.id}>{client.name[0]}</span><span>{client.name}</span></button>}
export const clientRoute=(c,view='daily',account='')=>({page:'ads',client:c.id,account,view})
export function SummaryTable({day,go,list=clients,compact=false}){
 const ranked=list.map(c=>({c,ids:idsOf(c),today:cost(idsOf(c),day),previous:cost(idsOf(c),shift(day,-1)),week:period(idsOf(c),day)})).sort((a,b)=>(b.today??-1)-(a.today??-1))
 return <div className="table-wrap summary-table"><table><thead><tr><th>客户名称</th><th className="optional">账户数</th><th className="num">当日消耗</th><th className="num">较前日</th><th className="num optional">本月累计</th><th className="num secondary-col">近 7 天返点试算</th><th className="num">操作</th></tr></thead>
 <tbody>{ranked.slice(0,compact?5:undefined).map(({c,ids,today,previous,week})=><tr key={c.id}><td><ClientName client={c} onClick={()=>go(clientRoute(c))}/></td><td className="optional muted">{ids.length} 户</td><td className="num"><b>{money(today)}</b></td><td className="num"><Change value={growth(today,previous)}/></td><td className="num optional">{money(mtd(ids,day))}</td><td className="num secondary-col">{week.missing?'资料不全':week.zeroBase?'两种试算':money(week.bonus)}</td>
 <td className="num"><span className="action-pair"><Button kind="link" onClick={()=>go(clientRoute(c))}>日耗</Button><Button kind="link" onClick={()=>go(clientRoute(c,'rebate'))}>返点</Button></span></td></tr>)}</tbody></table>
 {!ranked.length&&<p className="empty">当前日期没有可核对的客户日报。</p>}</div>
}
export function Metric({label,icon:Icon,tone,value,note,onClick}){
 return <button className="metric" onClick={onClick}><div><span className={'metric-icon '+tone}><Icon size={17}/></span>{label}<IconChevronRight className="mchev" size={15}/></div><strong>{value}</strong><span className="note">{note}</span></button>
}
export function Overview({day,setDay,tradeDay,setTradeDay,session,go,last,inventory,range}){
 const amount=cost(allIds,day),before=cost(allIds,shift(day,-1))
 const client=clients.find(c=>c.id===last?.client)
 const current=client&&(!last.account||client.accounts.some(a=>a.id===last.account))
 const ids=current?(last.account?[last.account]:idsOf(client)):[]
 const trial=current?period(ids,day,range):null
 const active=accountList.filter(a=>spend(a.id,day)>0).length
 const meta=coverage(day)
 const tasks=[
   [IconUsers,'blue','核对账户消耗',allIds.length?active+' 户有消耗 · '+allIds.length+' 户已报':'当日暂无日报',{page:'ads',view:'accounts'}],
   [IconCalendarPlus,'green','查看开团排期','查看真实团次和已完成订单选品参考',{page:'trade',view:'groups'}],
   [IconClockDollar,'amber','核对应收应付','查看往来台账和吉客云财务单',{page:'finance',view:'receive'}]
 ]
 return <div className="stack overview">
  <div className="page-heading"><h1>经营工作台</h1><div className="row"><span className="muted sub">广告日期</span><DayPick day={day} setDay={setDay}/></div></div>
  {current&&<div className="resume-client">
   <strong>{client.name} · {last.account?'尾号 '+last.account.slice(-4):'全部账户'}</strong>
   <Button kind="link" onClick={()=>go({...last,view:'daily'})}>日耗 {money(cost(ids,day))}</Button>
   <Button kind="link" onClick={()=>go({...last,view:'rebate'})}>{range?'自选周期返点':'七天返点'} {trial.missing?'资料不全':trial.zeroBase?'两种试算':money(trial.bonus)}</Button>
   <Button kind="link" onClick={()=>go({page:'finance',view:'receive'})}>客户应收 <IconArrowRight size={16}/></Button>
  </div>}
  {(current||tradeDay!==session.today)&&<div className="between row">
   <b className="sub">全部客户汇总</b>
   {tradeDay!==session.today&&<div className="row"><span className="sub">销售截至 {tradeDay}</span>
    <Button kind="link" onClick={()=>setTradeDay(session.today)}>销售恢复今日</Button></div>}
  </div>}
  <div className="panel metrics" aria-label="全部客户汇总">
   <Metric icon={IconChartLine} tone="green" label="当日全域消耗" value={money(amount)} note={<>较前日 <Change value={growth(amount,before)}/></>} onClick={()=>go({page:'ads',view:'accounts'})}/>
   <Metric icon={IconUsers} tone="blue" label="投放客户" value={clients.length?<>{number(clients.length)}<small> 家</small></>:'—'} note={allIds.length?active+' / '+allIds.length+' 户有消耗':'当日暂无日报'} onClick={()=>go({page:'ads'})}/>
   <LiveIndicators day={tradeDay} go={go} inventory={inventory}/>
  </div>
  <div className="sub live-context">千川消耗按每日账户归属统计。销售单统计至 {tradeDay}，仅含吉客云最近同步的修改记录。库存取最新快照。{meta?.missing>0&&'有 '+meta.missing+' 户缺少金额，未按零计。'}{(meta.unmapped>0||meta.mismatches>0)&&'未明确归属或归属冲突的账户计入全域消耗，不用于返点试算。'}</div>
  <div className="dash-layout"><Trend day={day} ids={allIds} onDate={d=>go({page:'ads'},d)}/>
   <section className="panel todos"><div className="panel-head"><h2>日常核对</h2><span className="sub">正式账套</span></div>
    {tasks.map(([Icon,color,title,note,route])=><button key={title} onClick={()=>go(route)}><span className={'todo-icon '+color}><Icon size={19}/></span><span><b>{title}</b><small>{note}</small></span><IconChevronRight className="todo-arrow" size={16}/></button>)}
   </section>
  </div>
  <section className="panel"><div className="panel-head"><h2>客户投放排行</h2><Button kind="link" onClick={()=>go({page:'ads'})}>全部客户 <IconArrowRight size={16}/></Button></div>
   <SummaryTable compact day={day} go={go}/>
  </section>
 </div>
}
