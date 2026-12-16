import React, {useEffect, useState} from 'react'
import {Button, DayPick, Drawer, Tabs, Tag, money, number} from './ui.jsx'
import {api} from './liveApi.js'
import {completedSales, evidencePage, evidenceStatus, evidenceURL, ledgerRows, pullPlanSummary, sumCents, selectFunds, validatedDetail, validExactUnit} from './liveFinance.js'
import {financeSyncNotice} from '../../static/finance-evidence.js'
import './finance.css'
import './liveFinance.css'

const views=[['receive','客户应收'],['pay','品牌应付'],['funds','客户资金']]
const evidenceLabels={sales:'销售财务单',payable:'供应商应付单',customer_balance:'客户余额',supplier_balance:'供应商余额'}
const cash=v=>Number.isSafeInteger(v)?money(v):'—'

// Keep payload and request together. Never render a response under another party or date.
function useRead(url, validate, revision=0) {
  const [n, setN]=useState(0)
  const [result, setResult]=useState(null)
  useEffect(()=>{
    const request=new AbortController()
    api(url,{signal:request.signal}).then(data=>{
      if(!request.signal.aborted)setResult({url,n,revision,data:validate(data)})
    }).catch(error=>{
      if(!request.signal.aborted)setResult({url,n,revision,error:error?.status===403?'当前账号无权查看此项。':'未能读取有效记录，请重试。'})
    })
    return ()=>request.abort()
  },[url,n,revision])
  const current=result?.url===url&&result.n===n&&result.revision===revision?result:null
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

function Ledger({pay,scope,revision}) {
  const [q,setQ]=useState('')
  const [status,setStatus]=useState('')
  const [item,show]=useState(null)
  const side=pay?'ap':'ar', verb=pay?'付':'收'
  const request=useRead('/api/trade/settlements?side='+side, data=>ledgerRows(data.rows),revision)
  const rows=ledgerRows(request.data||[],scope,q,status)
  return <section className="panel">
    <div className="panel-head fx-filters">
      <h2>ERP 往来台账 <Tag>当前累计</Tag></h2>
      <div className="fx-actions">
        <input type="search" aria-label="筛选往来单位" placeholder={'搜索'+(pay?'品牌':'客户')} value={q} onChange={e=>setQ(e.target.value)}/>
        <select aria-label="台账状态" value={status} onChange={e=>setStatus(e.target.value)}>
          <option value="">全部状态</option><option value="open">未结清</option><option value="closed">余额为零</option><option value="credit">负余额</option>
        </select>
      </div>
    </div>
    <ReadState request={request}/>
    {request.data&&(!rows.length?<p className="fx-caption">{request.data.length?'没有符合条件的往来单位。':'尚未登记往来台账。'}此处只汇总 ERP 已登记的订单及收付款。销售单不自动计作应{verb}款。</p>:<>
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
  if(state==='unconfigured')return <p className="fx-caption">尚未接入{name}同步记录。<Button kind="link" onClick={openSettings}>查看连接状态</Button></p>
  if(state==='error')return <p role="alert" className="fx-caption lf-warn">{name}{sync_error==='pending'?'待续采':'同步异常'}。{financeSyncNotice(data)}<Button kind="link" onClick={openSettings}>查看连接状态</Button></p>
  const {rows,source_total}=data
  const empty=offset>0?'数据已更新，请返回首页。'
    :source_total!==0&&(query||scope)?'当前筛选没有匹配记录。'
    :sync_error||state==='stale'?'上次成功同步的区间内没有记录。':'本期查询返回 0 条记录。'
  return <>
    {(sync_error||state==='stale')&&<p className="fx-caption lf-warn" role="alert">{sync_error?financeSyncNotice(data):'同步延迟，下列记录只供历史核对。'}</p>}
    <p className="fx-caption">{balance?'余额月份':payable?'单据日期':'创建时间'} {start}{end!==start?' 至 '+end:''}{bill_source?' · 来源代码 '+bill_source:''} · {sync_error?'上次成功同步于':'同步于'} {observed_at}（北京）</p>
    {!rows.length?<p className="fx-caption">{empty}不能据此认定欠款为零。</p>:<>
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
      <p className="fx-caption">{balance?'余额按月列示，不跨月相加。':'原单金额不能证明已收款或已付款。'}「—」表示金额缺失。</p>
    </>}
    {(total>0||offset>0)&&<div className="lf-page">
      <span>{scope?'同名单位共 ':'共 '}{total} 条 · 第 {1+Math.floor(offset/limit)} 页</span>
      {offset>0&&<><Button onClick={()=>jump(0)}>首页</Button><Button onClick={()=>jump(Math.max(0,offset-limit))}>上一页</Button></>}
      {next_offset!=null&&<Button onClick={()=>jump(next_offset)}>下一页</Button>}
    </div>}
  </>
}

function SyncButton({kind,request,selected,choose,query,scope}){
  const status=request.data ? evidenceStatus(request.data,!!query,!!scope)
    : request.loading ? {label:'读取中…',tone:'gray'} : {label:'读取失败',tone:'amber'}
  return <button type="button" className="lf-source" aria-pressed={selected} aria-label={evidenceLabels[kind]}
    aria-describedby={'lf-status-'+kind} onClick={choose}>
    <b>{evidenceLabels[kind]}</b>
    <span id={'lf-status-'+kind}>
      <Tag tone={status.tone}>{status.label}</Tag>
      {status.stamp&&<small>{request.data.attempted_at?'最近尝试':'同步于'} {status.stamp}</small>}
    </span>
  </button>
}

function useEvidence(kind,q,offset,revision,exactUnit) {
  return useRead(evidenceURL(kind,q,offset,exactUnit),data=>evidencePage(data,kind,offset,exactUnit),revision)
}

function Evidence({pay,scope,openSettings,revision}) {
  const options=pay?['payable','supplier_balance']:['sales','customer_balance']
  const [kind,choose]=useState(options[0])
  const [text,setText]=useState('')
  const [query,setQuery]=useState('')
  const [offset,jump]=useState(0)
  const exactUnit=scope||null
  const canSearch=!exactUnit||kind===options[0]
  const balanceQuery=exactUnit?'':query
  const bills=useEvidence(options[0],query,kind===options[0]?offset:0,revision,exactUnit)
  const balances=useEvidence(options[1],balanceQuery,kind===options[1]?offset:0,revision,exactUnit)
  const request=kind===options[0]?bills:balances
  const plan=pullPlanSummary(request.data?.pull_plan)
  function search(e){
    e.preventDefault()
    if(!canSearch)return
    if(query===text.trim()&&!offset){bills.reload();if(!exactUnit)balances.reload()}
    jump(0);setQuery(text.trim())
  }
  return <section className="panel">
    <div className="panel-head fx-filters">
      <h2>吉客云财务 <Tag>只读 · 北京时间</Tag></h2>
      {plan&&<div className={'row sub'+(plan.warning?' lf-warn':'')} role={plan.warning?'alert':'status'}>
        <span>{plan.label}</span>
        {plan.hours&&<details><summary>采集时间</summary>{plan.hours}</details>}
      </div>}
    </div>
    <div className="lf-sources" role="group" aria-label="吉客云同步结果">
      {options.map((k,i)=><SyncButton key={k} kind={k} request={i===0?bills:balances} selected={k===kind}
        choose={()=>{choose(k);jump(0)}} query={i===0?query:balanceQuery} scope={scope}/>)}
    </div>
    <form className="lf-form" onSubmit={search}>
      {scope&&<span>仅列出同名往来单位，客户归属需核实。</span>}
      {canSearch&&<>
        <input aria-label={scope?'搜索财务单号':'搜索财务记录'} type="search"
          placeholder={scope?'在该客户内搜索单号':'公司、往来单位或单号'} value={text} maxLength={100} onChange={e=>setText(e.target.value)}/>
        <button className="btn btn-primary" type="submit">查询</button>
        {query&&<Button onClick={()=>{jump(0);setText('');setQuery('')}}>清空</Button>}
      </>}
    </form>
    <ReadState request={request}/>
    {canSearch&&query&&<p className="fx-caption">已查询「{query}」</p>}
    {request.data&&<EvidenceRows {...{scope,offset,jump,openSettings}} query={canSearch?query:''} data={request.data}/>}
  </section>
}

function SalesReference({day,setDay,today,go,revision}) {
  const params=new URLSearchParams({source:'jackyun',view:'evidence',scope:'all',group:'status',until:day})
  const request=useRead('/api/trade/orders?'+params,completedSales,revision)
  const {data}=request
  const done=data?.completed
  return <section className="panel lf-reference" aria-label="分销销售参考">
    <div className="panel-head">
      <h2>分销销售参考 <Tag>不计入应收或实收</Tag></h2>
      <Button kind="link" onClick={()=>go({page:'trade',view:'orders'})}>查看全部订单明细 →</Button>
    </div>
    <div className="lf-form">
      <Tag tone={day===today?'gray':'amber'}>销售截至 {day}</Tag>
      {day!==today&&<Button kind="soft" onClick={()=>setDay(today)}>销售恢复今日</Button>}
      <span>按全账套下单日统计，不影响上方原单和台账</span>
    </div>
    <ReadState request={request}/>
    {data?.state==='unavailable'&&<p className="fx-caption">吉客云销售单尚无可用快照。</p>}
    {done&&<>
      <div className="lf-stats">
        <span>全部订单（含取消）<b>{number(data.summary.orders)} 单</b></span>
        <span>已完成订单<b>{number(done.orders)} 单</b></span>
        <span>已完成商品销售金额<b>{done.lines?cash(done.sale_cents):'—'}</b></span>
      </div>
      <p className="fx-caption">
        {data.state==='stale'&&<Tag tone="amber">销售同步延迟</Tag>}
        仅含 {data.start} 至 {data.end} 修改的订单（北京）。
        {data.excluded_orders>0&&<>另有 {number(data.excluded_orders)} 单未列入快照。</>}
        {!done.lines?'本范围内没有已完成订单。':done.unknown_sales>0&&<>有 {number(done.unknown_sales)} 行未提供商品销售金额，合计暂缺。</>}
      </p>
    </>}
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
    {request.data&&(!rows.length?<p className="fx-caption">{scope||query?'当前筛选下没有匹配记录。':'截至所选日期还没有登记'+label+'记录。'}{advances?'此处需要 ERP 已登记的垫款单及回款流水。广告消耗不能证明已垫款。':deposits?'此处只显示 ERP 已登记的到账流水。':'此处需要已生效的授信额度或已登记的垫款。'}</p>:<>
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
  const [revision,refresh]=useState(0)
  const view=views.some(([k])=>route.view===k)?route.view:'receive'
  const pay=view==='pay',funds=view==='funds'
  const scope=pay?'':scopeClient||''
  const credit=['admin','finance'].includes(session.role)
  const canReadSales=session.agent_feed||session.role==='admin'
  return <div className="stack fx-root lf-root">
    <div className="page-heading"><h1>财务</h1>
      {funds?<DayPick label="财务截至日期" min="2000-01-01" day={day} setDay={setDay} max={session.today}/>:
        <div className="row"><span className="sub">仅重读已同步记录，不触发平台采集</span>
          <Button onClick={()=>refresh(n=>n+1)}>重新读取</Button>
        </div>}
    </div>
    <Tabs label="财务视图" options={views} value={view} onChange={v=>go({page:'finance',view:v})}/>
    {scope&&<div className="row"><Button kind="soft" onClick={clearClient} aria-label="清除客户范围">{scope} ×</Button><span className="sub">按名称完全匹配</span></div>}
    {pay&&scopeClient&&<p className="sub">按品牌显示全部供应商，广告客户筛选不适用于此页。</p>}
    {funds?<Funds key={scope} {...{scope,day,credit}}/>:<React.Fragment key={view+'-'+scope}>
      {!(session.agent_feed||credit)?<p className="sub">当前岗位可查 ERP 台账，未授权查看吉客云财务单和余额。</p>:
        !scope||validExactUnit(scope)?<Evidence {...{pay,scope,openSettings,revision}}/>:<p className="sub">客户名称过长或含无法检索的字符。请清除客户范围后按单号查询。</p>}
      <Ledger {...{pay,scope,revision}}/>
      {!pay&&canReadSales&&(scope
        ?<p className="sub">分销销售参考统计全账套订单。清除客户范围后可查看。</p>
        :<SalesReference {...{day,setDay,go,revision}} today={session.today}/>)}
    </React.Fragment>}
  </div>
}
