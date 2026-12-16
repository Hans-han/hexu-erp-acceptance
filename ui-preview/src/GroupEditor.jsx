import {onWorkspaceHistory} from './workspaceHistory.js'
import React,{useEffect,useMemo,useRef,useState} from 'react'
import {Button,Drawer,Modal,Tag,number} from './ui.jsx'
import {post,useRead} from './liveApi.js'
import {parseUseQty,stockView,stockRowCheck,hotCheckText} from './liveTrade.js'
import {stockName,stockSpec,stockUnit} from './stockDisplay.js'
import {selectedItem,conflicts,groupChange,stages,stockGap,selectProduct,reusePrices} from './groupChange.js'
import './groupEditor.css'

const labels={groups:'新建团次',window:'调整团期',items:'添加商品'}
const kinds=['代发','自有']
const pageSize=5
const testRow=r=>/测试|test/i.test([r.warehouseName,r.warehouseCode].join(' '))
const available=r=>number(parseUseQty(r.useQuantity))+' '+(stockUnit(r)||'单位未提供')

function InventoryPicker({groups,fields,trial,selection,setSelection,choose}){
  const {data,error,loading,retry}=useRead('/api/trade/stock?include_jackyun=1')
  const [query,setQuery]=useState('')
  const [warehouse,setWarehouse]=useState('')
  const [page,setPage]=useState(0)
  const [warn,setWarn]=useState('')
  const [plan,setPlan]=useState('')
  const view=useMemo(()=>{
    const v=stockView(data,query,warehouse)
    const rank=r=>testRow(r)?2:parseUseQty(r.useQuantity)>0?0:1
    v.rows.sort((a,b)=>rank(a)-rank(b))
    return v
  },[data,query,warehouse])
  if(loading)return <p role="status">正在读取吉客云库存…</p>
  if(error||view.state!=='ready'||view.partial||data.jackyun.report_error)return <p role="alert">
    暂无完整库存快照。{!trial&&'可手动登记商品。'} <Button kind="link" onClick={retry}>重新读取</Button>
  </p>
  const report=data.jackyun
  const asOf=Date.parse((report.end||'').replace(' ','T')+'+08:00')
  const stale=!Number.isFinite(asOf)||Date.now()-asOf>4*3600000
  const row=selection?.row
  function pick(r){
    try{
      const item=selectedItem(data,r)
      setSelection({row:r,item})
      choose?.(item)
      setWarn('')
      setPlan('')
    }catch(e){setWarn(e.message)}
  }
  const others=row?conflicts(groups,row,fields.starts_at,fields.ends_at,fields.code):[]
  return <section className="ge-stock stack" aria-label="吉客云库存">
    <div><strong>吉客云库存</strong> <small>截至 {report.end||'未知'}（北京）</small>
      {stale&&<Tag tone="amber">时间不明或超过 4 小时，需复核</Tag>}
      <div className="sub">{hotCheckText(report)}</div>
    </div>
    {!row?<><div className="ge-grid">
      <input type="search" aria-label="搜索吉客云商品" placeholder="品名、货号、条码或规格" value={query}
        onChange={e=>{setQuery(e.target.value);setPage(0);setWarn('')}}/>
      <select aria-label="选择履约仓" value={warehouse} onChange={e=>{setWarehouse(e.target.value);setPage(0);setWarn('')}}>
        <option value="">全部仓库</option>
        {view.warehouses.map(w=><option key={w.id} value={w.id}>{w.name} · {w.id}</option>)}
      </select>
    </div>
    {view.rows.slice(page*pageSize,(page+1)*pageSize).map((r,i)=><div className="ge-option" key={i}>
      <div><b>{stockName(r)} {stockSpec(r)}</b> {testRow(r)&&<Tag tone="amber">测试仓</Tag>}
        <div className="sub">{r.goodsNo} · {r.skuBarcode||r.skuId} · {r.ownerName} · {r.warehouseName||r.warehouseCode}</div>
        <div>正品可用 {available(r)}</div>
      </div>
      <Button kind="soft" onClick={()=>pick(r)}>{trial?'试算':'选用'}</Button>
    </div>)}
    {!view.rows.length&&<p>当前范围没有匹配的库存。</p>}
    {view.rows.length>pageSize&&<div className="between">
      <Button disabled={page===0} onClick={()=>setPage(page-1)}>上一页</Button>
      <small>{page+1} / {Math.ceil(view.rows.length/pageSize)} 页 · {view.rows.length} 条</small>
      <Button disabled={(page+1)*pageSize>=view.rows.length} onClick={()=>setPage(page+1)}>下一页</Button>
    </div>}
    {warn&&<p className="ge-warn" role="alert">{warn}</p>}
    </>:<>
      <div className="between"><strong>{stockName(row)} {stockSpec(row)}</strong>
        <Button kind="link" onClick={()=>{setSelection(null);choose?.(null)}}>重新选择</Button>
      </div>
      <p>{row.ownerName} · {selection.item.warehouse} · {selection.item.sku}<br/>
        库存 ID {row.quantityId} · 正品可用 {available(row)}<br/>{stockRowCheck(report,row)}</p>
      {testRow(row)&&<p className="ge-warn">测试仓，请核对实际出货仓。</p>}
      {!trial&&row.ownerName&&row.ownerName!==(fields.kind==='自有'?'本公司':fields.brand)&&
        <p className="ge-warn">库存货主与当前归属名称不同，请确认。</p>}
      {others.length>0&&<p className="ge-warn" role="status">同一库存还关联了同期团次 {others.map(g=>g.code).join('、')}，请核对计划量。</p>}
      <div className="row"><label>计划量（{stockUnit(row)}）
        <input type="text" inputMode="numeric" maxLength="15" value={plan} placeholder="仅供试算"
          onChange={e=>setPlan(e.target.value)}/>
      </label><output>{stockGap(plan,row)}</output></div>
      <p className="sub">只比较本次计划与当前正品可用量。试算不占库存，不写入吉客云。</p>
    </>}
  </section>
}

export function StockTrial({groups,day,onClose}){
  const [selection,setSelection]=useState(null)
  return <Drawer className="ge" title="开团前查库存" subtitle={day+' · 仅按最近库存快照试算'} onClose={onClose}
    footer={<Button onClick={onClose}>返回排期</Button>}>
    <InventoryPicker groups={groups} fields={{starts_at:day+'T00:00:00',ends_at:day+'T23:59:59'}}
      selection={selection} setSelection={setSelection} trial/>
  </Drawer>
}

function initialFields(group,day,mode){
  return {code:group?.code||'GR-'+Date.now().toString(36).toUpperCase()+'-'+crypto.getRandomValues(new Uint16Array(1))[0],
    starts_at:group?.starts_at?.replace(' ','T')||day+'T00:00:00',
    ends_at:group?.ends_at?.replace(' ','T')||day+'T23:59:59',
    name:'',client:'',brand:group?.brand||'',mechanism:'',ar_node:stages[0],ap_node:stages[0],
    with_item:mode==='items',sku:'',item_name:'',warehouse:'品牌代发仓',kind:'代发',supply:'',cost:'',retail:''}
}

function useGuard(dirty,busy,onClose){
  const [prompt,setPrompt]=useState('')
  const field=useRef(null)
  function remember(e){
    if(e.target.matches('input,textarea,select'))field.current=e.target
  }
  function requestClose(){
    if(!busy)dirty?setPrompt('leave'):onClose()
  }
  function resume(){
    setPrompt('')
    const el=field.current
    if(el?.isConnected){
      const {selectionStart,selectionEnd}=el
      requestAnimationFrame(()=>{
        if(!el.isConnected)return
        el.focus({preventScroll:true})
        if(selectionStart!=null)el.setSelectionRange(selectionStart,selectionEnd)
      })
    }
  }
  React.useLayoutEffect(()=>{
    if(!dirty&&!busy)return
    const index=window.navigation?.currentEntry?.index
    const marker=history.state?.compact
    function protect(e){e.preventDefault();e.returnValue=true}
    function pop(e){
      // History entry ids are monotonic, but not contiguous after a back + branch.
      // Restore the real entry. Never add a dummy step or replace a forward entry.
      if(e.state?.compact===marker)return
      const delta=index-window.navigation?.currentEntry?.index
      history.go(delta||Math.sign(marker-e.state?.compact)||1)
      if(!busy)setPrompt(current=>current||'leave')
    }
    window.addEventListener('beforeunload',protect)
    const unsubscribe=onWorkspaceHistory(pop,{draft:true})
    return ()=>{
      window.removeEventListener('beforeunload',protect)
      unsubscribe()
    }
  },[busy,dirty])
  return {prompt,setPrompt,requestClose,remember,resume}
}

export function GroupEditor({mode,group,groups,day,onClose,onSaved}){
  const [fields,setFields]=useState(()=>initialFields(group,day,mode))
  const initial=useRef(fields)
  const [selection,setSelection]=useState(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const form=useRef(null)
  const creating=mode==='groups'
  const dirty=!!selection||Object.keys(initial.current).some(k=>fields[k]!==initial.current[k])
  const {prompt,setPrompt,requestClose,remember,resume}=useGuard(dirty,busy,onClose)
  const manual=prompt==='manual'
  const prior=fields.priceCache
  function change(name,value){
    const identity=name==='sku'||name==='warehouse'
    if(identity)setSelection(null)
    setFields(f=>identity?selectProduct(f,{...f,[name]:value}):{...f,[name]:value})
    setError('')
  }
  function choose(item){
    setFields(f=>selectProduct(f,item))
    setError('')
  }
  function input(name,label,props={}){
    return <label>{label}<input required name={name} value={fields[name]} maxLength={120}
      onChange={e=>change(name,e.target.value)} {...props}/></label>
  }
  function select(name,label,values){
    return <label>{label}<select name={name} value={fields[name]} onChange={e=>change(name,e.target.value)}>
      {values.map(v=><option key={v} value={v}>{v==='代发'?'品牌代发':v==='自有'?'自有库存':v}</option>)}
    </select></label>
  }
  async function save(allowManual=false){
    if(busy||!form.current.reportValidity())return
    setError('')
    try{
      const change=groupChange(mode,fields,selection?.item)
      if(fields.with_item&&!selection&&!allowManual){
        setPrompt('manual')
        return
      }
      setPrompt('')
      setBusy(true)
      await post('/api/trade/'+mode,change.body)
      onSaved(change)
    }catch(e){
      setError(e.message||'无法确认保存结果，请重新读取团次核对。')
      setBusy(false)
    }
  }
  return <>
    {prompt&&<Modal className="ge-confirm" onClose={resume} title={manual?'确认手工商品':'尚未保存'}>
      <section className="stack">
        <h2>{manual?'商品未关联吉客云库存':'要放弃尚未保存的更改吗？'}</h2>
        <p>{manual?<>「{fields.item_name}」 · {fields.sku} · {fields.warehouse}<br/>
          仅登记到 ERP 将无法按库存 ID 核对。需要关联时，请返回选用吉客云库存。</>:'放弃后，本次填写的内容无法恢复。'}</p>
        <div className="row">
          <Button data-focus onClick={resume}>{manual?'返回选库存':'继续填写'}</Button>
          {manual?<Button kind="primary" onClick={()=>save(true)}>仅登记 ERP</Button>:
            <Button className="ge-discard" onClick={onClose}>放弃更改</Button>}
        </div>
      </section>
    </Modal>}
    <Drawer title={labels[mode]} subtitle={group?group.code+' · '+group.name:'按北京时间登记'} className="ge"
    onClose={requestClose}
    footer={<>
      {error&&<p className="ge-warn" role="alert">{error}</p>}
      <small>保存将更新正式账套</small>
      <Button disabled={busy} onClick={requestClose}>取消</Button>
      <Button kind="primary" disabled={busy} onClick={()=>save()}>{busy?'正在保存…':'保存'}</Button>
    </>}>
    <form ref={form} onSubmit={e=>e.preventDefault()} onFocusCapture={remember}>
      <fieldset className="stack" disabled={busy}>
        {mode!=='items'&&<div className="ge-grid">
          {creating&&<>
            {input('code','团号')}
            {input('name','团次名称',{'data-focus':true})}
            {input('client','下游客户')}
            {input('brand','上游品牌')}
          </>}
          {input('starts_at','开团时间（北京时间）',{type:'datetime-local',step:1})}
          {input('ends_at','截团时间（北京时间）',{type:'datetime-local',step:1})}
          {creating&&<>
            {select('ar_node','下游应收确认节点',stages)}
            {select('ap_node','上游应付确认节点',stages)}
          </>}
        </div>}
        {creating&&<>
          <label>开团机制（选填）<textarea name="mechanism" value={fields.mechanism} maxLength={4000}
            placeholder="规格、买赠、包邮、优惠及费用承担" onChange={e=>change('mechanism',e.target.value)}/></label>
          <label className="row"><input type="checkbox" name="with_item" checked={fields.with_item}
            onChange={e=>change('with_item',e.target.checked)}/>同时添加首个商品</label>
        </>}
        {fields.with_item&&<>
          <InventoryPicker groups={groups} fields={fields} selection={selection} setSelection={setSelection} choose={choose}/>
          {prior&&fields.sku&&!fields.supply&&!fields.cost&&!fields.retail&&<div className="ge-prior">
            <b>商品或履约仓已变更，价格已清空</b>
            <small>上次报价 · {prior.item_name} · {prior.sku} · {prior.warehouse}</small>
            <small>供货 {prior.prices.supply||'—'} · 结算 {prior.prices.cost||'—'} · 标价 {prior.prices.retail||'—'}（元）</small>
            <Button kind="link" onClick={()=>setFields(reusePrices)}>沿用上一商品价格</Button>
          </div>}
          <div className="ge-grid">
            {input('sku','商品 SKU')}
            {input('item_name','商品名称')}
            {input('warehouse','履约仓')}
            {select('kind','库存归属',kinds)}
            {input('supply','下游供货单价（元）',{inputMode:'decimal'})}
            {input('cost','品牌结算单价（元）',{inputMode:'decimal'})}
            {input('retail','开团标价（元，选填）',{inputMode:'decimal',required:false})}
          </div>
          {fields.item_name.trim().length>120&&<p className="ge-warn">商品名称与规格合计超过 120 字，请精简。</p>}
          <p className={selection?'sub':'ge-warn'}>{selection?'已绑定吉客云库存。手改 SKU 或履约仓会解除绑定并清空报价。':
            '当前未绑定库存。手填商品仅登记到 ERP，如需绑定请从吉客云库存选用。'}</p>
        </>}
      </fieldset>
    </form>
  </Drawer></>
}
