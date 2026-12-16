import React, {useMemo, useRef, useState} from 'react'
import {Button, Tag, number} from './ui.jsx'
import {StockTotals, formatQty} from './StockTotals.jsx'
import {stockSummary} from './stockSummary.js'
import {stockName, stockSpec, stockUnit} from './stockDisplay.js'
import './stockOverview.css'

const badges = {
  negative: ['分仓为负','amber'], deficit: ['合计为负','red'], out: ['可用耗尽','red'], low: ['低可用','amber'],
  unknown: ['待核实','amber'], normal: ['高于阈值','green'], empty: ['零可用未预警','gray']
}
const modes = [['total','全部规格'], ['positive','合计可用为正'], ['alerts','库存预警'],
  ['unknown','待核实'], ['empty','零可用未预警']]
const alerts = ['deficit','out','low','negative']
const warehouse = r => r.warehouseName || r.warehouseCode || r.warehouseId || '仓库待核'
const pageSize = 30

function Quantity({value}) {
  const f = formatQty(value)
  return f ? <span className={f.neg?'so-neg':''}>{f.text}</span> : <span title="数据不完整">—</span>
}

function Sku({group:g, select, expanded, toggle}) {
  const [label,tone] = badges[g.status]
  const detail = g.rows.length > 1
  const unit = stockUnit(g) || '单位待核'
  const open = detail && expanded
  return <>
    <tr>
      <td className="so-product">
        <div className="lt-item">{stockName(g) || stockSpec(g) || '商品名称待核'}</div>
        <div className="sub lt-item">{[g.goodsName && stockSpec(g),g.goodsNo && '货号 '+g.goodsNo,g.skuBarcode && '条码 '+g.skuBarcode]
          .filter(Boolean).join(' · ') || (g.skuId ? 'SKU '+g.skuId : '规格待核')}</div>
      </td>
      <td className="so-owner">
        {detail ? number(g.warehouseCount)+' 仓' : !g.issues.length && warehouse(g.rows[0])}
        <div className="sub">{g.ownerName || g.ownerId || '货主待核'}</div>
        {g.issues.map(({row,reason,use,current,locked},i)=><div className="so-issue" key={i}>
          <strong>{warehouse(row)} · 可用 <Quantity value={use}/> {unit}</strong>
          <div>{reason} · 现存 <Quantity value={current}/> · 锁定 <Quantity value={locked}/></div>
        </div>)}
      </td>
      <td className="num so-current" data-label="当前"><Quantity value={g.currentQuantity}/></td>
      <td className="num so-locked" data-label="锁定"><Quantity value={g.lockedQuantity}/></td>
      <td className="num so-available"><Quantity value={g.useQuantity}/> {unit}</td>
      <td className="so-status">
        <div title={g.reason}><Tag tone={tone}>{label}</Tag></div>
        {g.issues.length>0 && <div><Tag tone="amber">分仓为负</Tag></div>}
      </td>
      <td className="so-action">{detail
        ? <Button kind="link" aria-expanded={open} onClick={()=>toggle(g.key)}>{open?'收起分仓':'查看分仓'}</Button>
        : <Button kind="link" onClick={()=>select(g.rows[0])}>核库存</Button>}</td>
    </tr>
    {open && <tr className="so-expanded"><td colSpan={7}>
      <div className="sub">{g.reason} · {unit}</div>
      {g.rows.map((r,i)=><div key={i} className="so-warehouse">
        <strong>{warehouse(r)}</strong>
        <span>当前 <Quantity value={r.currentQuantity}/></span>
        <span>锁定 <Quantity value={r.lockedQuantity}/></span>
        <span>可用 <Quantity value={r.useQuantity}/></span>
        <Button kind="link" onClick={()=>select(r)}>核库存</Button>
      </div>)}
    </td></tr>}
  </>
}

export function StockOverview({rows, threshold, setThreshold, select, mode, setMode, page, setPage, expanded, setExpanded}) {
  const [draft, edit] = useState(String(threshold))
  const list = useRef(null)
  const {groups,stats,units,warehouses,scoped} = useMemo(()=>stockSummary(rows,threshold,mode),[rows,threshold,mode])
  const valid = /^\d{1,9}$/.test(draft)
  const matches = scoped.groups
  const alertOnly = mode==='alerts' || alerts.includes(mode)
  const pages = Math.max(1,Math.ceil(matches.length/pageSize))
  const current = Math.min(page,pages)
  const choose = key => {setMode(key);setPage(1)}
  const toggle = key => setExpanded(open=>open.includes(key) ? open.filter(value=>value!==key) : [...open,key])
  function jump(next) {
    setPage(next)
    list.current.focus({preventScroll:true})
    list.current.scrollIntoView({block:'start'})
  }
  return <>
    <div className="so-modes" role="group" aria-label="库存总表筛选">
      {modes.map(([key,label])=><button key={key} type="button" aria-pressed={mode===key}
        className={key==='alerts'?'so-alerts':''} onClick={()=>choose(key)}>
        {label}<strong>{number(stats[key])}</strong></button>)}
    </div>
    <div className="so-scope">
      {alertOnly && <div className="between so-filtered">
        <strong>仅统计{mode==='alerts'?'预警':badges[mode][0]}规格，含这些规格在所选范围内的全部分仓。</strong>
        <Button kind="link" onClick={()=>choose('total')}>查看全部规格</Button>
      </div>}
      <div className="between">
        <strong>{mode==='total'?'搜索范围合计':'当前筛选小计'} · {number(scoped.warehouses)} 仓 · {number(scoped.totalRows)} 条分仓明细</strong>
        <span className="sub">同货主、同规格、同单位合并。正品可用已扣锁定。</span>
      </div>
      <StockTotals units={scoped.units}/>
      {matches.some(g=>!g.unitName) && <div className="sub">单位缺失的规格未计入合计，请核实明细。</div>}
      {mode!=='total' && <details className="so-other">
        <summary>查看筛选状态前的搜索范围合计 · {number(warehouses)} 仓 · {number(rows.length)} 条分仓明细</summary>
        <StockTotals units={units}/>
        {groups.some(g=>!g.unitName) && <div>未计入单位缺失的规格。</div>}
      </details>}
      {stats.negative>0 &&
        <div className="sub">合计可用为正也可能有分仓为负。总量预警和分仓异常分别标注，同一规格只计一次预警。</div>}
    </div>
    <div className="so-rules">
      <div className="row" role="group" aria-label="按预警类型筛选">
        {alerts.map(key=><button key={key} type="button" aria-pressed={mode===key}
          onClick={()=>choose(mode===key?'alerts':key)}>{badges[key][0]} · {number(stats[key])}</button>)}
      </div>
      <label>低可用阈值 ≤ <input value={draft} aria-label="低可用阈值" aria-invalid={!valid}
        type="text" inputMode="numeric" onChange={e=>{
          const v=e.target.value
          edit(v)
          if(/^\d{1,9}$/.test(v)){setThreshold(Number(v));setPage(1)}
        }}/></label>
      {!valid && <span role="alert">请填 0 至 999999999 的整数，目前沿用 {threshold}。</span>}
      <details>
        <summary>预警规则</summary>
        <p>按所选仓库的正品可用合计判断总量。小于零提示合计为负，有库存或锁定记录但合计为零提示可用耗尽。其余零可用记录单列，不自动建议补货。</p>
        <p>任一分仓现存或可用量为负，单独提示分仓为负。锁定量来自库存快照，具体占用单据需在吉客云核对。</p>
        <p>按各规格自己的计量单位判断。合计可用量大于 0 且不超过 {threshold} 时提示低可用，填 0 关闭。阈值会随本次操作保留，刷新页面后恢复默认值 10。数量缺失显示“—”，请先核对分仓。</p>
      </details>
    </div>
    {page>pages&&<p className="lt-window live-warn" role="status">规格页数已减少，已定位到最后一页。</p>}
    <div className="lt-window sub so-list-start" tabIndex={-1} ref={list} aria-live="polite">
      下方列表 · {badges[mode]?.[0] || modes.find(([key])=>key===mode)?.[1]} · {number(matches.length)} 个规格
      {mode==='total' && ' · 正可用优先'}
      {pages>1 && <span>第 {current} 页</span>}
    </div>
    {matches.length===0 ? <div className="empty">{rows.length?'当前筛选下没有对应规格。':'未找到库存明细，请检查搜索词或仓库。'}</div>
      : <>
        <div className="table-wrap">
          <table className="so-table" aria-label="库存总表">
            <thead><tr><th>商品 / 规格</th><th>仓库 / 货主</th><th className="num">当前库存</th>
              <th className="num">锁定</th><th className="num">正品可用</th><th>状态</th><th>操作</th></tr></thead>
            <tbody>{matches.slice((current-1)*pageSize,current*pageSize).map(g=>
              <Sku key={g.key} group={g} select={select} expanded={expanded.includes(g.key)} toggle={toggle}/>)}</tbody>
          </table>
        </div>
        {pages>1 && <div className="hx-pager">
          <Button disabled={current<=1} onClick={()=>jump(current-1)}>上一页</Button>
          <span className="sub">第 {current} / {pages} 页</span>
          <Button disabled={current>=pages} onClick={()=>jump(current+1)}>下一页</Button>
        </div>}
      </>}
  </>
}
