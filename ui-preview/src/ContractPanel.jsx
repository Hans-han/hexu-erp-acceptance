import React,{useState} from 'react'
import {Drawer,Button,Tag} from './ui.jsx'
import {post,useRead} from './liveApi.js'
import {product,newContract,contractRows,verifiedContract} from './contractTerms.js'
import './contractPanel.css'

const endpoint='/api/rebate-contracts'
const blank={account_id:'choose',start_date:'',end_date:'',rate:'',reference:''}
const rate=r=>Number.isInteger(r.customer_bps)?(r.customer_bps/100).toFixed(2)+'%':'未提供'
const stamp=v=>v?.replace('T',' ').slice(0,16)
function Terms({row}){
  return <div>
    <strong>{row.account_id||'客户全部账户'} · {rate(row)}</strong>
    <p>{row.start_date} 至 {row.end_date}</p>
    <p className="sub">合同依据　{row.reference}</p>
  </div>
}

export function ContractPanel({close}){
  const directory=useRead(endpoint+'?directory=1')
  const source=directory.data?.accounts
  const accounts=Array.isArray(source)?source:[]
  const clients=[...new Set(accounts.map(a=>a.customer).filter(Boolean))]
  const [client,setClient]=useState('')
  const ids=[...new Set(accounts.filter(a=>a.customer===client).map(a=>a.advertiser_id).filter(id=>/^\d{1,32}$/.test(id)))]
  const list=useRead(client?endpoint+'?'+new URLSearchParams({client,product}):'')
  const rows=contractRows(list.data,client)
  const [draft,setDraft]=useState(blank)
  const [mode,setMode]=useState('')
  const [reason,setReason]=useState('')
  const [pending,setPending]=useState(null)
  const [saved,setSaved]=useState(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
  const active=rows?.find(r=>r.id===mode)
  const checked=rows&&verifiedContract(rows,saved)
  function reset(next=''){
    setMode(next);setPending(null);setError('');setDraft(blank);setReason('');setSaved(null)
  }
  function field(name){
    return {value:draft[name],onChange:e=>{setDraft({...draft,[name]:e.target.value});setError('')}}
  }
  function prepare(){
    try{setPending(newContract(client,ids,draft))}catch(e){setError(e.message)}
  }
  async function submit(change){
    if(busy||!rows)return
    setBusy(true);setError('')
    try{
      await post(endpoint,change)
      reset();setSaved(change);list.retry()
    }catch(e){setError(e.message||'请重新核对合同记录。')}
    finally{setBusy(false)}
  }
  return <Drawer title="客户返点合同" subtitle="巨量千川 · 仅登记条款，不生成付款或分录" className="contract-panel"
    onClose={()=>{if(!busy)close()}} footer={<Button disabled={busy} onClick={close}>返回设置</Button>}>
    <div className="stack">
      {directory.loading?<p>正在读取客户目录…</p>:!Array.isArray(source)?
        <p role="alert">客户目录读取失败。<Button onClick={directory.retry}>重试</Button></p>:!clients.length?
        <p>暂无可用客户。</p>:<label>合同客户
          <select data-focus value={client} disabled={busy} onChange={e=>{setClient(e.target.value);reset()}}>
            <option value="">选择客户</option>{clients.map(c=><option key={c}>{c}</option>)}
          </select>
        </label>}
      {client&&(list.loading?<p>正在读取合同记录…</p>:!rows?
        <p role="alert">{saved?'已提交，暂时无法核实结果。':'合同列表读取失败。'} <Button onClick={list.retry}>重新读取</Button></p>:
        mode===''?<>
          <div className="between"><Button onClick={list.retry}>刷新</Button>
            <Button kind="primary" onClick={()=>reset('create')}>新增合同</Button></div>
          {saved&&<p role="status">{checked?'已核对合同 #'+checked.id+(saved.action==='void'?'，已作废。':'，已登记。'):
            '已提交，但回读结果不一致，请复核原记录，勿重复提交。'}</p>}
          {!rows.length&&<p>该客户暂无返点合同。</p>}
          {rows.map(r=>{
            const voided=r.void_at||r.void_by
            const status=voided?'已作废':r.end_date<today?'已到期':r.start_date>today?'未开始':'有效'
            return <section key={r.id} className="cp-record">
              <div className="between">
                <div><Tag tone={status==='有效'?'green':'gray'}>{status}</Tag> #{r.id} · 公司 {r.company_id}</div>
                {!voided&&<Button kind="link" onClick={()=>reset(r.id)}>作废</Button>}
              </div>
              <Terms row={r}/>
              <p className="sub">{r.created_by} 登记于 {stamp(r.created_at)}</p>
              {voided&&<p className="sub">{r.void_by} 作废于 {stamp(r.void_at)} · {r.void_reason}</p>}
            </section>
          })}
        </>:<>
          <h3>{active?'作废合同 #'+active.id:pending?'核对新增合同':'新增合同'}</h3>
          {active?<><Terms row={active}/><label>作废原因
            <input maxLength={300} value={reason} disabled={busy} onChange={e=>{setReason(e.target.value);setError('')}}/>
          </label><p>作废后原记录保留，不能恢复。</p></>:pending?<Terms row={pending}/>:<>
            <label>适用账户<select {...field('account_id')}>
              <option disabled value="choose">请选择范围</option><option value="">客户全部账户</option>
              {ids.map(id=><option key={id} value={id}>{id}</option>)}
            </select></label>
            <div className="cp-dates">
              <label>开始日期<input type="date" {...field('start_date')}/></label>
              <label>结束日期<input type="date" {...field('end_date')}/></label>
            </div>
            <label>客户返点率（%）<input inputMode="decimal" placeholder="0.5 表示 0.5%" {...field('rate')}/></label>
            <label>合同依据<input maxLength={300} placeholder="合同编号或条款出处" {...field('reference')}/></label>
          </>}
          {error&&<p className="live-warn" role="alert">{error}</p>}
          <div className="row">
            <Button disabled={busy} onClick={()=>reset()}>取消</Button>
            {pending&&<Button disabled={busy} onClick={()=>{setPending(null);setError('')}}>返回修改</Button>}
            {active?<Button disabled={busy||!reason.trim()} onClick={()=>submit({action:'void',id:active.id,reason:reason.trim()})}>确认作废</Button>:
              <Button kind="primary" disabled={busy} onClick={()=>pending?submit(pending):prepare()}>{pending?'确认提交':'核对条款'}</Button>}
          </div>
        </>)}
    </div>
  </Drawer>
}
