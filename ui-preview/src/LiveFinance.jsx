import React, {useEffect, useState} from 'react'
import {Button, DayPick, Drawer, Tabs, Tag, money} from './ui.jsx'
import {api} from './liveApi.js'
import {evidencePage, evidenceURL, ledgerRows, sumCents, selectFunds, validatedDetail} from './liveFinance.js'
import {financeSyncNotice} from '../../static/finance-evidence.js'
import './finance.css'
import './liveFinance.css'

const views=[['receive','客户应收'],['pay','品牌应付'],['funds','客户资金']]
const evidenceLabels={sales:'销售财务单',payable:'供应商应付单',customer_balance:'客户余额',supplier_balance:'供应商余额'}
const cash=v=>Number.isSafeInteger(v)?money(v):'—'

// Keep payload and request together. Never render a response under another party or date.
function useRead(url, validate) {
  const [n, setN]=useState(0)
  const [result, setResult]=useState(null)
  useEffect(()=>{
    const request=new AbortController()
    api(url,{signal:request.signal}).then(data=>{
      if(!request.signal.aborted)setResult({url,n,data:validate(data)})
    }).catch(error=>{
      if(!request.signal.aborted)setResult({url,n,error:error?.status===403?'当前账号无权查看此项。':'未能读取有效记录，请重试。'})
    })
    return ()=>request.abort()
  },[url,n])
  const current=result?.url===url&&result.n===n?result:null
  return {...current,loading:!current,reload:()=>setN(v=>v+1)}
}

function ReadState({request}) {
  if(request.loading)return <p role="status" className="fx-caption">正在读取…</p>
  if(request.error)return <p role="alert" className="fx-caption">{request.error} <Button kind="link" onClick={request.reload}>重新读取</Button></p>
  return null
}

function LedgerDetail({item, side, close}) {
  const receive=side==='ar', verb=receive?'收':'付'
  const params=new URLSearchParams({snapshot:side,[receive?'client':'brand']:item.party})
  const request=useRead('/api/trade/orders?'+params, data=>validatedDetail(data,side))
  const {data}=request
  return <Drawer title={item.party} subtitle={'ERP 订单行 · 应'+verb+'核对'} onClose={close} footer={<Button onClick={close}>返回核对</Button>}>
    <ReadState request={request}/>
    {data&&<div className="fx-sheet">
      <div className="fx-balance">未{verb}余额<br/><strong>{cash(data.balance)}</strong></div>
      {['total','paid','balance'].some(k=>item[k]!==data[k])&&<p role="alert">台账已变化，下方为重新读取的明细。返回后请刷新台账。</p>}
      <p>应{verb} {cash(data.total)} · 已{verb} {cash(data.paid)} · 共 {data.rows.length} 行</p>
      {data.rows.map(row=><dl key={row.id}>
        <dt>订单 / 行号</dt><dd>{row.order_no} / {row.line_no}</dd>
        <dt>团号 · 下单日</dt><dd>{row.group_code} · {row.ordered_on}</dd>
        <dt>商品</dt><dd>{row.item_name} · {row.sku}</dd>
        <dt>应{verb} / 已{verb}</dt><dd>{cash(receive?row.ar_cents:row.ap_cents)} / {cash(receive?row.received_cents:row.paid_cents)}</dd>
      </dl>)}
    </div>}
  </Drawer>
}

function Ledger({pay,scope}) {
  const [q,setQ]=useState('')
  const [status,setStatus]=useState('')
  const [item,show]=useState(null)
  const side=pay?'ap':'ar', verb=pay?'付':'收'
  const request=useRead('/api/trade/settlements?side='+side, data=>ledgerRows(data.rows))
  const rows=ledgerRows(request.data||[],scope,q,status)
  return <section className="panel">
    <div className="panel-head fx-filters">
      <h2>ERP 往来台账 <Tag>当前累计</Tag></h2>
      <div className="fx-actions">
        <input type="search" aria-label="筛选往来单位" placeholder={'搜索'+(pay?'品牌':'客户')} value={q} onChange={e=>setQ(e.target.value)}/>
        <select aria-label="台账状态" value={status} onChange={e=>setStatus(e.target.value)}>
          <option value="">全部状态</option><option value="open">未结清</option><option value="closed">余额为零</option><option value="credit">负余额</option>
        </select>
        <Button kind="link" onClick={request.reload}>刷新台账</Button>
      </div>
    </div>
    <ReadState request={request}/>
    {request.data&&(!rows.length?<p className="fx-caption">{scope||q||status?'没有符合条件的往来单位。':'尚未登记往来台账。'}销售单不自动计作应{verb}款。</p>:<>
      <p className="fx-caption">{rows.length} 家 · 应{verb} {cash(sumCents(rows,'total'))} · 已{verb} {cash(sumCents(rows,'paid'))} · 未{verb}余额 {cash(sumCents(rows,'balance'))}</p>
      <div className="table-wrap"><table aria-label="ERP 往来台账">
        <thead><tr><th>{pay?'上游品牌':'下游客户'}</th><th className="num">团次</th><th className="num">应{verb}</th><th className="num">已{verb}</th><th className="num">余额</th><th>操作</th></tr></thead>
        <tbody>{rows.map(r=><tr key={r.party}><td>{r.party}</td><td className="num">{r.groups}</td><td className="num">{cash(r.total)}</td><td className="num">{cash(r.paid)}</td><td className="num"><b>{cash(r.balance)}</b></td><td><Button kind="link" aria-label={r.party+' 明细'} onClick={()=>show(r)}>明细</Button></td></tr>)}</tbody>
      </table></div>
    </>)}
    {item&&<LedgerDetail side={side} item={item} close={()=>show(null)}/>}
  </section>
}

function EvidenceRows({data,scope,offset,jump,query,openSettings}) {
  const {kind,observed_at,start,end,state,bill_source,limit,total,next_offset,sync_error}=data
  const balance=kind.endsWith('_balance'), payable=kind==='payable'
  const name=evidenceLabels[kind]
  const balanceKind=payable?'supplier_balance':'customer_balance'
  const balanceFailed=!balance&&Array.isArray(data.failed_kinds)&&data.failed_kinds.includes(balanceKind)
  const balancePending=balanceFailed&&data.pending_kinds?.includes(balanceKind)
  if(state==='unconfigured')return <p className="fx-caption">尚未接入{name}同步记录。<Button kind="link" onClick={openSettings}>查看连接状态</Button></p>
  if(state==='error')return <p role="alert" className="fx-caption lf-warn">{name}{sync_error==='pending'?'待续采':'同步异常'}。{financeSyncNotice(data)}<Button kind="link" onClick={openSettings}>查看连接状态</Button></p>
  // Server search covers company, unit and bill number. Keep only exact unit names in scoped mode.
  const rows=scope?data.rows.filter(r=>r.unit===scope):data.rows
  return <>
    {balanceFailed&&<p className="fx-caption lf-warn" role="status">{evidenceLabels[balanceKind]}{balancePending?'待续采':'最近一次同步失败'}。请单独核对余额，原单数量无法证明欠款金额。</p>}
    {(sync_error||state==='stale')&&<p className="fx-caption lf-warn" role="alert">{sync_error?financeSyncNotice(data):'同步延迟，下列记录只供历史核对。'}</p>}
    <p className="fx-caption">{balance?'余额月份':payable?'单据日期':'创建时间'} {start}{end!==start?' 至 '+end:''}{bill_source?' · 来源代码 '+bill_source:''} · {sync_error?'上次成功同步于':'同步于'} {observed_at}（北京）</p>
    {!rows.length?<p className="fx-caption">{scope&&total?'本页没有同名往来单位。':query||scope?'没有匹配记录。':'本期查询返回 0 条记录。'}不能据此认定欠款为零。</p>:<>
      <div className="table-wrap"><table aria-label={name}>
        <thead><tr><th>往来单位 / 公司</th><th>{balance?'月份':'单号 / 日期'}</th>
          {!balance&&<th>单据 / 核销</th>}
          {payable?<><th className="num">收入</th><th className="num">支出</th></>:<th className="num">{balance?'期末余额':'原单金额'}</th>}
          {balance&&<th className="num">可用余额</th>}</tr></thead>
        <tbody>{rows.map((r,i)=><tr key={i}>
          <td>{r.unit}<small>{r.company}</small></td>
          <td>{balance?r.date:<>{r.bill_no}<small>{r.date}</small></>}</td>
          {!balance&&<td>{r.status||'—'} / {r.writeoff||'—'}</td>}
          {payable?<><td className="num">{cash(r.income_cents)}</td><td className="num">{cash(r.outgo_cents)}</td></>:<td className="num">{cash(r.amount_cents)}</td>}
          {balance&&<td className="num">{cash(r.available_cents)}</td>}
        </tr>)}</tbody>
      </table></div>
      <p className="fx-caption">{balance?'余额按月列示，不跨月相加。':'原单金额不能证明已收款或已付款。'}缺失金额标为「—」。</p>
    </>}
    {(total>0||offset>0)&&<div className="lf-page">
      <span>{scope?'本页同名单位 '+rows.length+' 条':'共 '+total+' 条'} · 第 {1+Math.floor(offset/limit)} 页</span>
      {offset>0&&<><Button onClick={()=>jump(0)}>首页</Button><Button onClick={()=>jump(Math.max(0,offset-limit))}>上一页</Button></>}
      {next_offset!=null&&<Button onClick={()=>jump(next_offset)}>下一页</Button>}
    </div>}
  </>
}

function Evidence({pay,scope,openSettings}) {
  const options=pay?['payable','supplier_balance']:['sales','customer_balance']
  const [kind,choose]=useState(options[0])
  const [text,setText]=useState('')
  const [query,setQuery]=useState('')
  const [offset,jump]=useState(0)
  const url=evidenceURL(kind,scope||query,offset)
  const request=useRead(url,data=>evidencePage(data,kind,offset))
  function search(e){
    e.preventDefault()
    if(query===text.trim()&&!offset)request.reload()
    jump(0);setQuery(text.trim())
  }
  return <section className="panel">
    <div className="panel-head fx-filters">
      <h2>吉客云财务 <Tag tone="green">只读</Tag></h2>
      <div className="row">{options.map(k=><Button key={k} aria-pressed={k===kind} kind={k===kind?'soft':'plain'} onClick={()=>{choose(k);jump(0)}}>{evidenceLabels[k]}</Button>)}</div>
    </div>
    <form className="lf-form" onSubmit={search}>
      {scope?<span>仅列出同名往来单位，客户归属需核实。</span>:<>
        <input aria-label="搜索财务记录" type="search" placeholder="公司、往来单位或单号" value={text} maxLength={100} onChange={e=>setText(e.target.value)}/>
        <button className="btn btn-primary" type="submit">查询</button>
        {query&&<Button onClick={()=>{jump(0);setText('');setQuery('')}}>清空</Button>}
      </>}
      <Button kind="link" onClick={request.reload}>重新读取</Button>
    </form>
    <ReadState request={request}/>
    {!scope&&query&&<p className="fx-caption">已查询「{query}」</p>}
    {request.data&&<EvidenceRows {...{scope,query,offset,jump,openSettings}} data={request.data}/>}
  </section>
}

function Funds({day,scope,credit}) {
  const [kind,choose]=useState('advances')
  const [query,setQuery]=useState('')
  const options=[['advances','垫款回款'],['deposits','客户预存']]
  if(credit)options.push(['credit','客户授信'])
  const active=kind==='credit'&&!credit?'advances':kind
  const path=active==='credit'?'/api/credit':'/api/ads/'+active
  const request=useRead(path+'?date='+encodeURIComponent(day), data=>{
    selectFunds(data,active,day)
    return data
  })
  const rows=request.data?selectFunds(request.data,active,day,scope,query):[]
  const advances=active==='advances',deposits=active==='deposits'
  const label=options.find(([v])=>v===active)[1]
  return <section className="panel">
    <div className="panel-head fx-filters">
      <div className="row">{options.map(([k,name])=><Button key={k} aria-pressed={active===k} kind={active===k?'soft':'plain'} onClick={()=>choose(k)}>{name}</Button>)}</div>
      <div className="fx-actions">
        <input type="search" aria-label="搜索客户资金" placeholder="客户、流水或账户" value={query} onChange={e=>setQuery(e.target.value)}/>
        <Button kind="link" onClick={request.reload}>刷新资金</Button>
      </div>
    </div>
    <ReadState request={request}/>
    {request.data&&(!rows.length?<p className="fx-caption">{scope||query?'当前筛选下没有匹配记录。':'截至所选日期还没有登记'+label+'记录。'}{advances?'广告消耗不能证明已垫款。':''}</p>:<>
      <p className="fx-caption">{rows.length} 条 · 截至 {day}
        {advances&&<> · 累计垫款 {cash(sumCents(rows,'amount'))} · 待收本金 {cash(sumCents(rows,'remaining'))}</>}
        {deposits&&<> · 累计到账 {cash(sumCents(rows,'amount'))} · 未分配 {cash(sumCents(rows,'remaining'))}</>}
      </p>
      <div className="table-wrap"><table aria-label={label}>
        <thead><tr><th>客户</th>
          {advances?<><th>垫款单 / 到期日</th><th className="num">本金</th><th className="num">已回款</th><th className="num">待收</th><th>状态</th></>:
            deposits?<><th>流水 / 到账日</th><th className="num">到账</th><th className="num">未分配</th></>:
            <><th>生效日</th><th className="num">获批授信</th><th className="num">已用</th><th className="num">可用</th></>}
        </tr></thead>
        <tbody>{rows.map(r=><tr key={r.ref||r.client}>
          <td>{r.client}{r.account_id&&<small>{r.account_id}</small>}</td>
          {advances?<><td>{r.ref}<small>{r.date} 至 {r.due}</small></td>
            <td className="num">{cash(r.amount)}</td><td className="num">{cash(r.paid)}
              {r.payments?.length>0&&<details><summary>{r.payments.length} 笔回款</summary>{r.payments.map(p=><small key={p.ref}>{p.date} · {p.ref} · {cash(p.amount)}</small>)}</details>}
            </td><td className="num">{cash(r.remaining)}</td><td><Tag tone={r.overdue?'red':'gray'}>{r.remaining===0?'已结清':r.overdue?'逾期 '+r.overdue+' 天':'待回款'}</Tag></td></>:
            deposits?<><td>{r.ref}<small>{r.received_on}</small></td><td className="num">{cash(r.amount)}</td><td className="num">{cash(r.remaining)}</td></>:
            <><td>{r.effective_on||'—'}</td><td className="num">{cash(r.limit_cents)}</td><td className="num">{cash(r.used_cents)}</td><td className="num">{cash(r.available_cents)}</td></>}
        </tr>)}</tbody>
      </table></div>
    </>)}
  </section>
}

export function LiveFinance({route,go,day,setDay,scopeClient,clearClient,session,openSettings}) {
  const view=views.some(([k])=>route.view===k)?route.view:'receive'
  const pay=view==='pay',funds=view==='funds'
  const scope=pay?'':scopeClient||''
  const credit=['admin','finance'].includes(session.role)
  return <div className="stack fx-root lf-root">
    <div className="page-heading"><h1>财务</h1>
      {funds?<DayPick label="财务截至日期" min="2000-01-01" day={day} setDay={setDay} max={session.today}/>:<span className="sub">ERP 当前台账 · 吉客云按同步期间列示</span>}
    </div>
    <Tabs label="财务视图" options={views} value={view} onChange={v=>go({page:'finance',view:v})}/>
    {scope&&<div className="row"><Button kind="soft" onClick={clearClient} aria-label="清除客户范围">{scope} ×</Button><span className="sub">按名称完全匹配</span></div>}
    {pay&&scopeClient&&<p className="sub">按品牌显示全部供应商，广告客户筛选不适用于此页。</p>}
    {funds?<Funds key={scope} {...{scope,day,credit}}/>:<React.Fragment key={view+'-'+scope}>
      <Ledger pay={pay} scope={scope}/>
      {(session.agent_feed||credit)&&(scope.length<=100?<Evidence pay={pay} scope={scope} openSettings={openSettings}/>:<p className="sub">客户名称超过吉客云检索长度。请清除客户范围后按单号查询。</p>)}
    </React.Fragment>}
  </div>
}
