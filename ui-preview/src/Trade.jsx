import React, {useEffect, useState} from 'react'
import {IconBuildingWarehouse, IconCalendarMonth, IconCalendarWeek,
  IconCheck, IconChevronLeft, IconChevronRight, IconPlus, IconSearch, IconX} from '@tabler/icons-react'
import {Tabs,Drawer,Button,Tag,money} from './ui.jsx'
import {FIRST_DAY,LAST_DAY} from './model.js'
import {createPlanner} from './stockPlan.js'
import './trade.css'

const today = '2026-12-15'
const latestSales = LAST_DAY
const companies = ['山野研究所','有间好物','禾木生活']
const stocks = ['杭州一仓','宁波二仓']
const catalogue = [
  ['HX-2601','山茶氨基酸洁面乳','120 ml / 支',79,1350,246],
  ['HX-2602','云朵舒缓保湿面霜','50 g / 罐',159,0,488],
  ['HX-2603','青柚轻盈洗发水','480 ml / 瓶',89,397,190],
  ['HX-2604','晚樱修护精华液','30 ml / 瓶',199,38,14],
  ['HX-2605','积雪草水润面膜','5 片 / 盒',49,840,610],
  ['HX-2606','白茶木质香沐浴露','500 ml / 瓶',69,0,0],
  ['HX-2607','野蔷薇润手霜','65 g / 支',39,320,452],
  ['HX-2608','多效水润防晒乳','40 ml / 支',128,73,160],
]
export const PRODUCTS = catalogue.map(([sku,name,spec,price,...quantities])=>({
  sku, name, spec, price:price*100,
  warehouses:quantities.map((available,i)=>({name:stocks[i],available})),
  available:quantities.reduce((n,x)=>n+x,0)
}))
const statuses = ['待发货','已发货','已完成','已取消']
const pad = n=>String(n).padStart(2,'0')
export const ORDERS = Array.from({length:56},(_,i)=>{
  const {name,sku,price}=PRODUCTS[(i*3+Math.floor(i/8)*2)%PRODUCTS.length]
  const date='2026-12-'+pad(14-Math.floor(i/8))
  const status=i%9===5?'已取消':i<3?'待发货':i<14?'已发货':'已完成'
  const qty=1+(i*7+1)%5
  return {no:'XS'+date.slice(2).replaceAll('-','')+pad(80-i),date,sku,name,status,
    company:companies[i%3],qty,amount:price*qty}
})

function shift(value,days,months=0){
  const d=new Date(value+'T12:00:00Z')
  if(months){
    const n=d.getUTCDate()
    d.setUTCMonth(d.getUTCMonth()+months,1)
    const last=new Date(Date.UTC(d.getUTCFullYear(),d.getUTCMonth()+1,0))
    d.setUTCDate(Math.min(last.getUTCDate(),n))
  }
  d.setUTCDate(d.getUTCDate()+days)
  return d.toISOString().slice(0,10)
}
const weekStart=day=>shift(day,-((new Date(day+'T12:00:00Z').getUTCDay()+6)%7))
const short=day=>Number(day.slice(5,7))+' 月 '+Number(day.slice(-2))+' 日'
const decimal=n=>n.toLocaleString('zh-CN')
const find=(q,...fields)=>fields.join(' ').toLowerCase().includes(q.trim().toLowerCase())
const productOf=sku=>PRODUCTS.find(p=>p.sku===sku)

// Saved drafts and the last selected planning date live only while this page is open.
const planner=createPlanner(PRODUCTS)
let plannedDay=today
let lastNew
export function stockSnapshot(){return planner.snapshot()}
export function resetPlans(){planner.reset();plannedDay=today;lastNew=undefined}

function Plan({value,select,drafts,onEdit}){
  const [whole,toggle]=useState(false)
  const month=value.slice(0,7)
  const start=weekStart(whole ? month+'-01' : value)
  const cells=Array.from({length:whole?42:7},(_,i)=>shift(start,i))
    .filter((d,i)=>i<28||shift(d,-(i%7)).slice(0,7)<=month)
  const jump=delta=>select(shift(value,whole?0:delta*7,whole?delta:0))
  const onDay=drafts.filter(row=>row.date===value)
  const stock=stockSnapshot()
  return <section className="panel hx-plan">
    <div className="hx-bar">
      <div className="hx-actions">
        <strong>{value.slice(0,4)} 年 {Number(month.slice(-2))} 月</strong>
        <button className="hx-plain" aria-label={whole?'上月':'上周'} onClick={()=>jump(-1)}><IconChevronLeft size={17}/></button>
        <button className="hx-plain" aria-label={whole?'下月':'下周'} onClick={()=>jump(1)}><IconChevronRight size={17}/></button>
        <button className="hx-plain" onClick={()=>select(today)}>今天</button>
      </div>
      <button className="hx-plain" aria-expanded={whole} onClick={()=>toggle(!whole)}>
        {whole?<IconCalendarWeek size={16}/>:<IconCalendarMonth size={16}/>}{whole?'收起月历':'展开月历'}
      </button>
    </div>
    <div className="hx-calendar" aria-label="开团日期">
      {Array.from('一二三四五六日',d=><span key={d}>周{d}</span>)}
      {cells.map(d=>{
        const n=drafts.filter(r=>r.date===d).length
        return <button key={d} onClick={()=>select(d)} aria-pressed={value===d}
          aria-label={short(d)+(n?'，'+n+' 个团次':'')}
          className={(month===d.slice(0,7)?'':'outside')+(d===today?' is-today':'')}>
          <span>{Number(d.slice(-2))}</span>{n>0&&<small>{n} 团</small>}
        </button>
      })}
    </div>
    <div className="hx-plan-line">
      <span>{short(value)}</span>
      {onDay.length===0 ? <span className="hx-muted">暂无团次，选好商品即可创建草稿</span> :
        onDay.map(row=>{
          const conflict=!row.locked && planner.review(row,stock).some(c=>c.overBy)
          return <button key={row.id} className={'hx-plain'+(conflict?' hx-risk':'')} onClick={()=>onEdit(row)}>
            {row.title}<small>{row.locked?'已模拟锁定':conflict?'草稿 · 库存不足':'草稿'}</small>
          </button>
        })}
    </div>
    {onDay.length>0&&<div className="sub hx-disclaimer">草稿不占库存。模拟锁定仅影响本次预览，刷新清空，不写入正式系统。</div>}
  </section>
}

const views=[['groups','开团管理'],['orders','订单明细'],['stock','商品与库存']]
const badge=n=>n===0 ? <Tag tone="red">缺货</Tag> : n<60 ? <Tag tone="amber">库存偏低</Tag> : null

function Filter({q,setQ,hint}){
  return <div className="hx-filter">
    <IconSearch size={17} aria-hidden="true"/>
    <input type="search" value={q} aria-label={hint} placeholder={hint} onChange={e=>setQ(e.target.value)}/>
    {q&&<button className="hx-plain" aria-label="清空搜索" onClick={()=>setQ('')}><IconX size={15}/></button>}
  </div>
}

function ProductsList({initial,calendar,onStock,day,scopeClient}){
  const [q,setQ]=useState(initial)
  const [wh,setWh]=useState('')
  const rows=stockSnapshot().filter(p=>find(q,p.sku,p.name,p.spec))
  const salesKnown=day>='2026-12-08' && (!scopeClient||companies.includes(scopeClient))
  const salesInfo=!salesKnown?'当前客户或日期暂无销售样例':(day==='2026-12-08'?'12 月 8 日':'12 月 8 日至 '+short(day))+' 的有效订单'
  const quantities=new Map()
  if(calendar)for(const o of ORDERS){
    if(o.date<=day && o.status!=='已取消' && (!scopeClient||o.company===scopeClient)){
      quantities.set(o.sku,(quantities.get(o.sku)||0)+o.qty)
    }
  }
  const orderQty=sku=>quantities.get(sku)||0
  if(calendar)rows.sort((a,b)=>orderQty(b.sku)-orderQty(a.sku))
  return <section className="panel">
    <div className="hx-catalogue hx-bar">
      <div>
        <h2>{calendar?'选品参考':'分仓库存'}</h2>
        <div className="sub">{calendar?((scopeClient||'全部客户')+' · '+salesInfo):'预览可用量已扣除模拟锁定 · 低于 60 件提示'}</div>
      </div>
      <div className="hx-actions hx-controls">
        <Filter q={q} setQ={setQ} hint="搜索商品名、货号或规格"/>
        {!calendar&&<select aria-label="仓库" value={wh} onChange={e=>setWh(e.target.value)}>
          <option value="">全部仓库</option>{stocks.map(w=><option key={w}>{w}</option>)}
        </select>}
      </div>
    </div>
    {!rows.length ? <div className="empty">没有匹配的商品 <Button kind="link" onClick={()=>setQ('')}>查看全部</Button></div> :
      <div className="table-wrap"><table>
        <thead><tr><th>商品 / 货号</th><th className="hx-desktop">规格</th>
          {calendar?<th className="num">销售件数</th>:
            !wh&&stocks.map(w=><th className="num hx-desktop" key={w}>{w}</th>)}
          <th className="num">{wh?'仓内可用':'可用库存'}</th><th className="num">操作</th>
        </tr></thead>
        <tbody>{rows.map(p=>{
          const n=wh?p.warehouses.find(w=>w.name===wh).available:p.available
          return <tr key={p.sku}>
            <td><b>{p.name}</b><div className="sub">{p.sku}<span className="hx-mobile"> · {p.spec}</span></div></td>
            <td className="hx-desktop">{p.spec}</td>
            {calendar ? <td className="num">{salesKnown?decimal(orderQty(p.sku)):'—'}</td> :
              !wh&&p.warehouses.map(w=><td className="num hx-desktop" key={w.name}>{decimal(w.available)}</td>)}
            <td className="num"><div className="hx-avail">{badge(n)}<b>{decimal(n)}</b></div></td>
            <td className="num"><Button kind="link" onClick={()=>onStock(p)}>核库存</Button></td>
          </tr>
        })}</tbody>
      </table></div>}
  </section>
}

function OrdersList({initial,scopeClient,clearClient,day,setDay,onDetails}){
  const [company,setCompany]=useState(scopeClient)
  useEffect(()=>setCompany(scopeClient),[scopeClient])
  const [q,setInput]=useState(initial)
  const [status,setStatus]=useState('')
  const [mode,setMode]=useState('until')
  const [offset,setOffset]=useState(0)
  const change=(fn,v)=>{fn(v);setOffset(0)}
  useEffect(()=>setOffset(0),[day,scopeClient])
  const rows=ORDERS.filter(o=>(!company||o.company===company)&&(mode==='until'?o.date<=day:o.date===day)&&(!status||o.status===status)&&find(q,o.no,o.sku,o.name,o.company))
  const canceled=rows.filter(o=>o.status==='已取消').length
  const clearCompany=()=>{if(company){change(setCompany,'');clearClient?.()}}
  const hasFilters=!!(q||status||mode==='exact')
  const reset=()=>{
    if(!hasFilters)return clearCompany()
    setInput('');setStatus('');setMode('until');setOffset(0)
  }
  const limit=10
  const statusTag=s=><Tag tone={{已取消:'gray',已完成:'green',待发货:'amber',已发货:'blue'}[s]}>{s}</Tag>
  return <section className="panel">
    <div className="hx-catalogue hx-bar">
      <div className="hx-actions hx-controls">
        {company&&<button type="button" className="hx-plain hx-company" aria-label={'清除订单客户筛选 '+company} onClick={clearCompany}>{company}<IconX size={14}/></button>}
        <Filter q={q} setQ={v=>change(setInput,v)} hint="订单号、商品、货号或客户"/>
        <select aria-label="订单状态" value={status} onChange={e=>change(setStatus,e.target.value)}>
          <option value="">全部状态</option>{statuses.map(s=><option key={s}>{s}</option>)}
        </select>
        <div className="hx-order-date">
          <select aria-label="下单日期范围" value={mode} onChange={e=>change(setMode,e.target.value)}>
            <option value="exact">当天</option><option value="until">截至</option>
          </select>
          <input aria-label={mode==='until'?'订单截至日期':'下单日期'} type="date" value={day} min={FIRST_DAY} max={latestSales} onChange={e=>{
            if(e.target.value && e.target.validity.valid)change(setDay,e.target.value)
          }}/>
        </div>
        {(company||hasFilters)&&<Button kind="link" onClick={reset}>清空筛选</Button>}
        {day!==latestSales&&<Button kind="link" onClick={()=>change(setDay,latestSales)}>最新日期</Button>}
      </div>
      <span className="muted" role="status">{`共 ${rows.length} 单 · 有效 ${rows.length-canceled} 单 · 已取消 ${canceled} 单`}</span>
    </div>
    {!rows.length ? <div className="empty">{day<'2026-12-08'?'当前日期暂无订单样例，请选择 12 月 8 日至 14 日。':company&&!companies.includes(company)?'当前客户暂无分销订单样例，清空筛选可查看其他客户。':'没有符合条件的订单，请调整筛选条件。'}</div> :
      <div className="table-wrap"><table>
        <thead><tr><th>订单 / 日期</th><th>商品</th><th className="hx-desktop">客户</th>
          <th className="num hx-desktop">件数</th><th className="num">订单金额</th><th className="hx-desktop">状态</th></tr></thead>
        <tbody>{rows.slice(offset,offset+limit).map(o=><tr key={o.no}>
          <td><Button kind="link" onClick={()=>onDetails(o)}>{o.no}</Button><div className="sub">{o.date}</div></td>
          <td className="hx-order-item">{o.name}<div className="sub">{o.sku}</div></td><td className="hx-desktop">{o.company}</td>
          <td className="num hx-desktop">{o.qty}</td><td className="num">{money(o.amount)}<span className="hx-mobile"><br/>{statusTag(o.status)}</span></td>
          <td className="hx-desktop">{statusTag(o.status)}</td>
        </tr>)}</tbody>
      </table></div>}
    {rows.length>limit&&<div className="hx-pager">
      <Button disabled={!offset} onClick={()=>setOffset(offset-limit)}>上一页</Button>
      <span>{offset/limit+1} / {Math.ceil(rows.length/limit)}</span>
      <Button disabled={offset+limit>=rows.length} onClick={()=>setOffset(offset+limit)}>下一页</Button>
    </div>}
  </section>
}

function StockNotice({check,children}){
  if(!check || check.invalid || (!check.others.length && !check.shortBy))return null
  const {shortBy,overBy,qty,available,others,holders,total}=check
  return <div className={overBy?'hx-conflict hx-warning':'hx-note'} role="status">
    {shortBy ? <b>本团需 {qty} 件，可用 {available} 件，超出 {shortBy} 件。请减量或换仓，整团暂无法确认。</b> :
      <b>同日同仓合计 {total} 件，可用 {available} 件{overBy?'，超出 '+overBy+' 件。':'。'}</b>}
    {!!shortBy&&others.length>0&&<div>全部同日草稿共 {total} 件，合计超出 {overBy} 件。</div>}
    {others.length>0&&<div>同日其他草稿　{others.map(r=>r.title+' '+r.qty+' 件').join('、')}</div>}
    {!!shortBy&&holders.length>0&&<div>已模拟锁定　{holders.map(r=>short(r.date)+' '+r.title+' '+r.qty+' 件').join('、')}</div>}
    {!!overBy&&!shortBy&&<div>可先确认本团，其他草稿须按剩余库存调整。</div>}
    {children}
  </div>
}

function Warehouse({product:p,draft,date,onBack,onConfirm}){
  const [wh,setWh]=useState(null)
  const [qty,setQty]=useState('1')
  const count=Number(qty)
  const already=wh ? draft?.lines.find(l=>l.sku===p.sku&&l.wh===wh.name)?.qty||0 : 0
  const validQty=Number.isSafeInteger(count)&&count>=1&&Number.isSafeInteger(count+already)
  const valid=!!wh&&validQty&&count+already<=wh.available
  return <Drawer title="核对库存" subtitle={p.sku} onClose={onBack}
    footer={<><Button onClick={onBack}>{draft?'返回草稿':'取消'}</Button>
      <Button kind="primary" disabled={!valid} onClick={()=>onConfirm({sku:p.sku,wh:wh.name,qty:count})}>带入团次草稿</Button></>}>
    <div className="hx-stock">
      <h2>{p.name}</h2>
      <p className="muted">规格　{p.spec}</p>
      <div className="hx-bar"><strong>选择仓库</strong><span>共可用 {decimal(p.available)} 件</span></div>
      {p.warehouses.map(w=>{
        const selected=wh===w
        return <button type="button" className="hx-warehouse" key={w.name} aria-pressed={selected}
          disabled={!w.available} onClick={()=>setWh(w)}>
          <IconBuildingWarehouse size={21}/>
          <b>{w.name}</b><span>{w.available?'可用 '+decimal(w.available)+' 件':'暂无库存'}</span>
          <span className="hx-radio">{selected&&<IconCheck size={14}/>}</span>
        </button>
      })}
      <label className="hx-field">计划件数
        <input type="number" value={qty} min="1" step="1" max={wh?wh.available-already:undefined} onChange={e=>setQty(e.target.value)}/>
      </label>
      {already>0&&<div className="muted">该仓已有 {already} 件在草稿中，添加后将合并。</div>}
      {wh&&!validQty&&<p role="alert" className="hx-warning">请填写正整数，合计不超过 {wh.available} 件。</p>}
      {wh&&validQty&&<StockNotice check={planner.review({id:draft?.id,date:draft?.date||date,lines:[{sku:p.sku,wh:wh.name,qty:count+already}]})[0]}/>}
      <p className="hx-note">{p.available?'核对规格和仓库后再带入。草稿仅保留在预览中，不会预占库存。':'两个仓库均无可用库存，请返回选择其他商品。'}</p>
    </div>
  </Drawer>
}

function Draft({draft,update,onClose,onAdd,onSave,error,scopeClient}){
  const set=(key,v)=>update({...draft,[key]:v})
  const checks=planner.review(draft)
  const invalid=!draft.title.trim()||!draft.date||draft.date<'1900-01-01'||draft.date>'2099-12-31'||checks.some(c=>c.invalid)
  const missingCustomer=scopeClient&&!companies.includes(scopeClient)&&!draft.company
  const canConfirm=!invalid&&!missingCustomer&&checks.length>0&&!checks.some(c=>c.shortBy)
  if(draft.locked)return <Drawer title="已模拟锁定" subtitle={draft.title} onClose={onClose} footer={<Button onClick={onClose}>返回排期</Button>}>
    <div className="hx-stock">
      <b>{draft.date} · {draft.company||'暂未选择客户'}</b>
      {checks.map(c=><div className="hx-item" key={c.sku+c.wh}><div><b>{productOf(c.sku).name}</b><div className="sub">{c.sku} · {c.wh}</div></div>
        <div>锁定 {c.qty} 件<div className="sub">当前可用 {c.available} 件</div></div>
      </div>)}
      <p className="hx-note">模拟锁定仅影响本次预览，刷新清空，不写入正式系统。</p>
    </div>
  </Drawer>
  return <Drawer title={draft.locked===false?'编辑团次草稿':'新建团次'} subtitle="草稿不占库存。模拟确认将锁定本次预览库存，刷新清空，不写入正式系统。" onClose={onClose}
    footer={<><Button onClick={onClose}>取消</Button>
      <Button onClick={()=>onSave(false)} disabled={invalid}>保存草稿</Button>
      <Button kind="primary" onClick={()=>onSave(true)} disabled={!canConfirm}>模拟确认</Button></>}>
    <div className="hx-stock">
      <label className="hx-field">团次名称<input data-focus maxLength={36} value={draft.title} placeholder="例如 12 月护肤专场" onChange={e=>set('title',e.target.value)}/></label>
      <label className="hx-field">开团日<input type="date" value={draft.date} min="1900-01-01" max="2099-12-31" onChange={e=>set('date',e.target.value)}/></label>
      <label className="hx-field">下游客户<select value={draft.company} onChange={e=>set('company',e.target.value)}>
        <option value="">稍后选择</option>{companies.map(c=><option key={c}>{c}</option>)}</select></label>
      {missingCustomer&&<div className="sub">「{scopeClient}」尚未关联分销客户，请手动选择下游客户。</div>}
      <div className="hx-bar"><strong>团商品 · {draft.lines.length} 项</strong><Button kind="link" onClick={onAdd}><IconPlus size={16}/>添加商品</Button></div>
      {!draft.lines.length&&<p className="hx-note">可以先保存排期，商品和仓库稍后补充。</p>}
      {draft.lines.map((l,i)=>{
        const p=productOf(l.sku)
        const check=checks[i]
        const transfer=check.shortBy ? planner.transfer(draft,check) : null
        return <div key={l.sku+l.wh}>
          <div className="hx-item">
            <div><b>{p.name}</b><div className="sub">{p.sku} · {p.spec}</div><div>{l.wh} · 可用 {check.available} 件</div></div>
            <label className="hx-qty"><input type="number" min="1" step="1" aria-label={l.sku+' '+l.wh+'计划件数'} value={l.qty}
              onChange={e=>set('lines',draft.lines.map((item,j)=>i===j?{...item,qty:e.target.value===''?'':Number(e.target.value)}:item))}/>件</label>
            <Button kind="link" onClick={()=>set('lines',draft.lines.filter((_,j)=>i!==j))}>移除</Button>
          </div>
          {check.invalid?<p className="hx-warning" role="alert">请填写正整数。</p>:<StockNotice check={check}>
            {transfer&&<div className="hx-transfer">
              <Button onClick={()=>set('lines',transfer.lines)}>转至{transfer.wh} {transfer.qty} 件</Button>
              <span>只调整草稿，仍需模拟确认。</span>
            </div>}
          </StockNotice>}
        </div>
      })}
      {error&&<p role="alert" className="hx-warning">{error}</p>}
    </div>
  </Drawer>
}

function Picker({onClose,onPick}){
  const [q,setQ]=useState('')
  const hits=stockSnapshot().filter(p=>find(q,p.sku,p.name,p.spec))
  return <Drawer title="添加商品" subtitle="选择后核对仓库和规格" onClose={onClose}
    footer={<Button onClick={onClose}>返回草稿</Button>}>
    <div className="hx-stock">
      <Filter q={q} setQ={setQ} hint="搜索商品名、货号或规格"/>
      {!hits.length&&<div className="empty">未找到商品</div>}
      {hits.map(p=><div className="hx-item" key={p.sku}>
        <div><b>{p.name}</b><div className="sub">{p.sku} · {p.spec}</div></div>
        <Button kind="link" onClick={()=>onPick(p)}>核库存</Button>
      </div>)}
    </div>
  </Drawer>
}

export function Trade({route,go,day=latestSales,setDay,toast,onPlanChange,scopeClient='',clearClient}){
  const emptyDraft=date=>({...planner.create(date),company:companies.includes(scopeClient)?scopeClient:''})
  const view=route.view||'groups'
  const orderClient=route.q===undefined||ORDERS.some(o=>o.no===route.q)?scopeClient:''
  const [date,setDate]=useState(plannedDay)
  const drafts=planner.list()
  const [error,setError]=useState('')
  const [current,setCurrent]=useState(null)
  const [product,setProduct]=useState(null)
  const [order,setOrder]=useState(null)
  const [drawer,setDrawer]=useState('')
  const [version,setVersion]=useState(0)
  const select=d=>{plannedDay=d;setDate(d)}
  const edit=d=>{setError('');setCurrent(d);setDrawer('draft')}
  useEffect(()=>{
    if(route.newDraft && route.newDraft!==lastNew){
      lastNew=route.newDraft
      edit(emptyDraft(plannedDay))
    }
  },[route.newDraft])
  useEffect(()=>{
    if(!route.newDraft)setDrawer('')
    setVersion(n=>n+1)
  },[view,route.q,route.until])
  function stock(p){
    setCurrent(null);setProduct(p);setDrawer('warehouse')
  }
  function add(line){
    const baseTitle=short(date)+' · '+product.name
    let title=baseTitle
    let indexTitle=2
    while(drafts.some(r=>r.date===date&&r.title===title))title=`${baseTitle}（${indexTitle++}）`
    const data=current||{...emptyDraft(date),title}
    const lines=[...data.lines]
    const index=lines.findIndex(l=>l.sku===line.sku&&l.wh===line.wh)
    if(index===-1)lines.push(line)
    else lines[index]={...line,qty:Number(lines[index].qty)+line.qty}
    edit({...data,lines})
  }
  function save(lock){
    const {row,error}=planner.submit(current,lock)
    if(error){setError(error);return}
    if(lock)onPlanChange?.()
    select(row.date)
    setDrawer('')
    if(view!=='groups')go({page:'trade',view:'groups'})
    else document.querySelector('.hx-plan')?.scrollIntoView({block:'nearest'})
    toast?.(short(row.date)+(lock?'已模拟锁定整团库存，刷新清空':'的团次草稿已保存'))
  }
  return <div className="stack hx-trade">
    <div className="page-heading"><h1>分销</h1>
      {view!=='orders'&&<Button kind="primary" onClick={()=>edit(emptyDraft(date))}><IconPlus size={17}/>新建团次</Button>}
    </div>
    <Tabs options={views} value={view} label="分销视图" onChange={v=>go({page:'trade',view:v})}/>
    {view==='groups'&&<Plan value={date} select={select} drafts={drafts} onEdit={edit}/>}
    {view==='orders' ? <OrdersList key={version} scopeClient={orderClient} clearClient={clearClient} initial={route.q||''} day={day} setDay={setDay} onDetails={o=>{setOrder(o);setDrawer('order')}}/> :
      <ProductsList key={version} scopeClient={scopeClient} calendar={view==='groups'} initial={route.q||''} day={day} onStock={stock}/>}
    {drawer==='order'&&<Drawer title="订单明细" subtitle={order.no} onClose={()=>setDrawer('')}
      footer={<Button onClick={()=>setDrawer('')}>返回订单</Button>}>
      <dl className="hx-details">
        {[['下游客户',order.company],['下单日',order.date],['状态',order.status],['商品',order.name],
          ['货号',order.sku],['规格',productOf(order.sku).spec],['件数',order.qty],['订单金额',money(order.amount)]].map(([k,v])=>
          <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
      </dl><p className="hx-note">{order.status==='已取消'?'此订单已取消，未计入选品参考。':''}订单金额仅供销售核对，实际收付请查看财务。</p>
    </Drawer>}
    {drawer==='warehouse'&&<Warehouse date={date} product={product} draft={current} onBack={()=>setDrawer(current?'draft':'')} onConfirm={add}/>}
    {drawer==='draft'&&<Draft draft={current} scopeClient={scopeClient} update={edit} error={error} onClose={()=>setDrawer('')} onAdd={()=>setDrawer('pick')} onSave={save}/>}
    {drawer==='pick'&&<Picker onClose={()=>setDrawer('draft')} onPick={p=>{setProduct(p);setDrawer('warehouse')}}/>}
  </div>
}
