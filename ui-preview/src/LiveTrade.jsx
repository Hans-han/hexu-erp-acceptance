import React, {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react'
import {Button, DayPick, Drawer, Tag, Tabs, money, number} from './ui.jsx'
import {api, useRead as useEndpoint} from './liveApi.js'
import {StockRefresh} from './StockRefresh.jsx'
import {StockOverview} from './StockOverview.jsx'
import {GroupEditor, StockTrial} from './GroupEditor.jsx'
import {boundMeasure, confirmGroupChange, stageName} from './groupChange.js'
import {countedByPiece, stockName, stockSpec, stockUnit} from './stockDisplay.js'
import {statuses} from '../../static/order-reader.js'
import {parseUseQty, stockView, resolveGroupStock, hotCheckText, stockRowCheck, orderRow, amountExplanation, orderUrl} from './liveTrade.js'
import './trade.css'
import './liveTrade.css'

const views = [['groups','开团管理'],['orders','订单明细'],['stock','商品与库存']]
const stockEndpoint = '/api/trade/stock?include_jackyun=1'
const canRead = data => ['ready','stale'].includes(data?.state) && Array.isArray(data.rows)
const matches = (q, ...fields) => fields.some(v => String(v ?? '').toLowerCase().includes(q.trim().toLowerCase()))
const time = v => v?.replace('T',' ').slice(0,16) || '—'
const price = n => Number.isSafeInteger(n) ? money(n) : '未提供'

// Never leave results belonging to the previous key on screen, even during a slow response.
function useRead(url, refresh) {
  const [result,setResult] = useState(null)
  useEffect(()=>{
    const controller=new AbortController()
    const {signal}=controller
    api(url,{signal}).then(data=>{
      if(!signal.aborted)setResult({url,refresh,data})
    }).catch(()=>{
      if(!signal.aborted)setResult({url,refresh,error:true})
    })
    return ()=>controller.abort()
  },[url,refresh])
  return result?.url===url && result.refresh===refresh ? result : null
}

function Loading({result, retry, name}){
  if (!result) return <p className="empty" role="status">正在读取{name}…</p>
  const absent = result.data?.state==='unavailable'
  return <div className="empty" role="alert">{name}{absent?'尚未接入':'读取失败'}。<Button kind="link" onClick={retry}>重新读取</Button></div>
}

function SalesWindow({data}) {
  return <div className="lt-window sub">
    {data.state==='stale'&&<Tag tone="amber">更新延迟，超过 24 小时</Tag>}
    <span>修改时间 {time(data.start)} 至 {time(data.end)}（北京）</span>
    <span>同步于 {time(data.observed_at)}</span>
    {data.legacy_amounts&&data.summary&&<span>旧快照只有终端金额，商品金额待重新同步。</span>}
    {data.excluded_orders>0&&<span>另有 {number(data.excluded_orders)} 单因删除或资料不全未列入快照</span>}
  </div>
}

function SalesAmounts({ detail }) {
  const item = orderRow(detail);
  const explanation = amountExplanation(item);
  const rows = [
    { key: 'sale_cents', label: '商品销售金额', value: item.sale_cents },
    { key: 'allocated_cents', label: '分摊后金额', value: item.allocated_cents },
    { key: 'amount_cents', label: '终端销售金额', value: item.amount_cents },
  ];

  return (
    <section className="sales-amounts" aria-label="商品销售金额明细">
      <dl className="stack">
        {rows.map(({ key, label, value }) => (
          <div className="between" key={key}>
            <dt>{label}</dt>
            <dd className="num">{price(value)}</dd>
          </div>
        ))}
      </dl>
      {explanation && <p className="sub">{explanation}</p>}
    </section>
  );
}

function SalesCoverage({data}){
  if(data.legacy_amounts)return <p className="sub">旧快照只含终端销售金额。商品金额和分摊后金额待重新同步。</p>
  const stats=data.sales_coverage
  if(!stats||!data.total)return null
  return <details className="sub lt-tools">
    <summary>商品销售金额为零 {number(stats.zero_sales)} 行 · 未提供 {number(stats.unknown_sales)} 行 · 查看金额口径</summary>
    <p>当前筛选内，零金额商品中有 {number(stats.zero_gifts)} 行标明赠品。另有 {number(stats.terminal_zero_with_sale)} 行终端金额为零，但商品销售金额大于零。</p>
    <p>分摊后金额缺少 {number(stats.unknown_allocated)} 行。三种金额均按吉客云商品行分别读取，不累加。点击订单号可对照终端金额。</p>
  </details>
}

// One in-memory object per history entry. Never cache amounts, quantities or API responses.
function useEntry(memory,key,initial) {
  const [value,setValue]=useState(()=>memory[key] ?? initial)
  useLayoutEffect(()=>{memory[key]=value},[memory,key,value])
  return [value,setValue]
}

function useLine(memory,rows,keyOf,ready) {
  const [identity,remember]=useEntry(memory,'line',null)
  const [clicked,setClicked]=useState(null)
  const [lost,setLost]=useState(false)
  // A duplicate is inspectable by clicking it, but cannot be reopened by guessing after a refresh.
  const candidates=ready && identity ? rows.filter(row=>keyOf(row)===identity) : []
  const selected=candidates.includes(clicked) ? clicked : candidates.length===1 ? candidates[0] : null
  useLayoutEffect(()=>{
    if(!ready || !identity)return
    if(!selected){setLost(true);remember(null);setClicked(null)}
    else if(!clicked && Number.isFinite(memory.lineY))window.scrollTo(0,memory.lineY)
  },[ready,identity,selected,clicked,memory])
  function select(row){
    if(row)memory.lineY=window.scrollY
    setLost(false)
    setClicked(row)
    remember(row?keyOf(row):null)
  }
  return [selected,select,lost]
}

const saleKey = r => JSON.stringify([r.order_no,r.line_id,r.sku,r.ordered_at])

function SaleLines({initial,day,setDay,session,go,refresh,retry,memory}) {
  const [text,setText]=useEntry(memory,'text',initial)
  const [q,setQ]=useEntry(memory,'q',initial)
  const [page,setPage]=useEntry(memory,'page',{day,offset:0})
  const [pageMoved,setPageMoved]=useState(false)
  const offset=page.day===day ? page.offset : 0
  function jump(offset){ setPage({day,offset}); setDetail(null); setPageMoved(false) }
  function search(value){ setQ(value.trim()); jump(0) }
  const result=useRead(orderUrl(q,offset,day),refresh)
  const data=result?.data
  const valid=canRead(data) && data.until===day && data.offset===offset &&
    Number.isSafeInteger(data.total) && Number.isSafeInteger(data.order_count) &&
    Number.isSafeInteger(data.limit) && data.limit>0 &&
    data.rows.length===Math.max(0,Math.min(data.total-offset,data.limit)) &&
    data.next_offset===(offset+data.limit<data.total?offset+data.limit:null)
  const [line,setDetail,lost]=useLine(memory,data?.rows,saleKey,valid)
  const detail=line && orderRow(line)
  useEffect(()=>{
    if(valid && offset && offset>=data.total){
      setPage({day,offset:Math.max(0,Math.ceil(data.total/data.limit)-1)*data.limit})
      setPageMoved(true)
    }
  },[valid,offset,data,day])
  useEffect(()=>{
    if(text.trim()===q)return
    const timer=setTimeout(()=>search(text),300)
    return ()=>clearTimeout(timer)
  },[text,q,day])
  const rows=valid ? data.rows.map(orderRow) : []
  return <section className="panel">
    <div className="panel-head">
      <div><h2>吉客云销售单</h2><p className="sub">按下单日截止，限已同步的修改记录，含取消单。分摊后金额仅供核对，不能用作收款凭证。</p></div>
      <DayPick label="订单截至日期" day={day} setDay={v=>{setDay(v);jump(0)}} min="2000-01-01" max={session.today}/>
    </div>
    <form className="lt-tools row" onSubmit={e=>{e.preventDefault();search(text)}}>
      <input type="search" aria-label="搜索吉客云销售单" maxLength={100} value={text}
        placeholder="搜索订单号、商品名或货号" onChange={e=>setText(e.target.value)}/>
      <Button type="submit" kind="primary">搜索</Button>
      {(text||q)&&<Button onClick={()=>{setText('');search('')}}>清空搜索</Button>}
      {day!==session.today&&<Button kind="link" onClick={()=>{setDay(session.today);jump(0)}}>截至今天</Button>}
    </form>
    {text.trim()!==q || !valid ? <Loading result={text.trim()===q?result:null} retry={retry} name="销售单"/>:<>
      <SalesWindow data={data}/>
      {pageMoved&&<p className="lt-window live-warn" role="status">订单页数已减少，已定位到最后一页。</p>}
      {lost&&<p className="lt-window live-warn" role="alert">当前页已无法唯一确认原订单行，请重新选择。</p>}
      <SalesCoverage data={data}/>
      <div className="between lt-tools">
        <span role="status">共 {number(data.order_count)} 单 · {number(data.total)} 行</span>
        {data.total>data.limit||offset>0?<div className="row">
          {offset>0&&<Button kind="link" onClick={()=>jump(0)}>首页</Button>}
          <Button disabled={!offset} onClick={()=>jump(Math.max(0,offset-data.limit))}>上一页</Button>
          {rows.length>0&&<small>第 {Math.floor(offset/data.limit)+1} / {Math.ceil(data.total/data.limit)} 页</small>}
          <Button disabled={data.next_offset===null} onClick={()=>jump(data.next_offset)}>下一页</Button>
        </div>:null}
      </div>
      {rows.length===0?<div className="empty">{offset?'数据已更新，请返回首页。':'修改时间范围内没有符合条件的明细，可调整下单截止日或关键词。'}</div>:
        <div className="table-wrap"><table aria-label="吉客云销售单商品明细">
          <thead><tr><th>订单号 / 下单时间</th><th>商品 / 货号</th><th>状态</th><th className="num">数量</th><th className="num">商品销售金额</th><th className="num">分摊后金额</th></tr></thead>
          <tbody>{rows.map((r,i)=><tr key={data.rows[i].line_id||i}>
            <td><Button kind="link" onClick={()=>setDetail(data.rows[i])}>{r.order_no}</Button><div className="sub">{time(r.ordered_at)}</div></td>
            <td className="lt-item">{r.goods_name||'商品名未提供'} {r.gift===1&&<Tag>赠品</Tag>}<div className="sub">{r.sku||'—'}</div></td>
            <td>{statuses.get(r.status)||'状态码 '+r.status}</td><td className="num">{number(r.qty)}</td>
            <td className="num">{price(r.sale_cents)}</td><td className="num">{price(r.allocated_cents)}</td>
          </tr>)}</tbody>
        </table></div>}
      {detail&&<Drawer title="销售明细" subtitle={detail.order_no} onClose={()=>setDetail(null)}
        footer={<><Button onClick={()=>setDetail(null)}>返回列表</Button>
          {detail.sku&&<Button kind="primary" onClick={()=>go({page:'trade',view:'stock',q:detail.sku})}>按货号查库存</Button>}</>}>
        <div className="stack lt-details">
          <h3>{detail.goods_name||detail.sku}</h3>
          <p>货号　{detail.sku||'—'}</p><p>下单时间　{detail.ordered_at}（北京）</p>
          <p>销售状态　{statuses.get(detail.status)||'状态码 '+detail.status}</p>
          <p>数量　{number(detail.qty)}</p><SalesAmounts detail={detail}/>
          <p className="sub">以上为同一商品行的不同金额，不相加，不作为收款或结算凭证。</p>
        </div>
      </Drawer>}
    </>}
  </section>
}

const PAGE_SIZE = 30;

function stockRowKey(r) {
  return JSON.stringify([r.quantityId,r.ownerId,r.warehouseId,r.skuId,r.skuBarcode,r.goodsNo,r.unitName])
}

const STOCK_MODES = [
  ['all', '全部记录', (s) => s.positive + s.zero + s.negative + s.unknown],
  ['positive', '可用大于 0', (s) => s.positive],
  ['zero', '可用为 0', (s) => s.zero],
  ['negative', '可用小于 0', (s) => s.negative],
  ['unknown', '可用量缺失', (s) => s.unknown],
  ['current', '当前库存大于 0', (s) => s.currentPositive],
];

function StockStatusFilter({ mode, onChange, stats }) {
  return (
    <div className="lt-tools row" role="group" aria-label="库存状态">
      {STOCK_MODES.map(([key, label, count]) => {
        if (key === 'unknown' && !count(stats) && key !== mode) return null;
        const on = mode === key;
        return <Button key={key} kind={on?'primary':'plain'} aria-pressed={on}
          onClick={() => onChange(key)}>{label} · {number(count(stats))} 条</Button>;
      })}
    </div>
  );
}

const rawQty = value => value == null || value === '' ? '未提供' : String(value);

function StockTable({ data, initial, go, canReadOrders, threshold, setThreshold, memory }) {
  const [q, setQ] = useEntry(memory,'q',initial?.q || '');
  const [warehouseId, setWarehouseId] = useEntry(memory,'warehouseId',initial?.warehouseId || '');
  const [mode, setMode] = useEntry(memory,'mode','all');
  const [details, setDetails] = useEntry(memory,'details',false);
  const [status, setStatus] = useEntry(memory,'status',initial?.status || 'total');
  const [fuzzy, setFuzzy] = useEntry(memory,'fuzzy',false);
  const [excludeTest, setExcludeTest] = useEntry(memory,'excludeTest',false);
  const [summaryPage,setSummaryPage] = useEntry(memory,'summaryPage',1);
  const [page, setPage] = useEntry(memory,'detailPage',1);
  const [expanded,setExpanded] = useEntry(memory,'expanded',[]);
  const list = useRef(null)

  const target = initial?.groupItem;
  const match = useMemo(() => target ? resolveGroupStock(data, target) : null, [data, target]);
  // A hidden warehouse status must never remove rows before grouping by SKU.
  const warehouseMode = details || !data?.jackyun?.kind ? mode : 'all'
  const view = useMemo(() => {
    if (!match) return stockView(data, q, warehouseId, warehouseMode, excludeTest, fuzzy);
    return stockView({jackyun:{kind:'inventory',rows:match.row ? [match.row] : []}});
  }, [match, data, q, warehouseId, warehouseMode, excludeTest, fuzzy]);

  const canSummarize = !target && view.state === 'ready' && !view.partial;
  const summary = canSummarize && !details;
  const [selected,setSelected,lost] = useLine(memory,view.rows,stockRowKey,view.state==='ready')
  const sortedRows = useMemo(() => {
    if (summary || view.state !== 'ready') return [];
    return [...view.rows].sort((a, b) => {
      const qa = parseUseQty(a.useQuantity);
      const qb = parseUseQty(b.useQuantity);
      if (qa === null && qb === null) return 0;
      if (qa === null) return 1;
      if (qb === null) return -1;
      return qb - qa;
    });
  }, [summary, view.state, view.rows]);

  const totalPages = Math.max(1, Math.ceil(sortedRows.length / PAGE_SIZE));
  const currentPage = Math.min(page, totalPages);
  function jump(next){
    setPage(next)
    list.current.focus({preventScroll:true})
    list.current.scrollIntoView({block:'start'})
  }
  const pageRows = useMemo(
    () => sortedRows.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE),
    [sortedRows, currentPage]
  );

  const observedAt = data?.jackyun?.observed_at || '';
  const asOf = Date.parse((data?.jackyun?.end || '').replace(' ', 'T') + '+08:00');
  const stale = !Number.isFinite(asOf) || asOf>Date.now() || Date.now()-asOf > 4*3600000;
  const hasFilter = Boolean(q.trim() || warehouseId || excludeTest || (summary ? status !== 'total' : mode !== 'all'));
  function resetPages(){
    setSummaryPage(1)
    setPage(1)
    if(lost)setSelected(null)
  }

  const clearFilters = () => {
    setQ('');
    setWarehouseId('');
    setMode('all');
    setStatus('total');
    setExpanded([]);
    setExcludeTest(false);
    setFuzzy(false);
    resetPages();
  };

  const selectedQty = selected ? parseUseQty(selected.useQuantity) : null;
  const orderQuery = selected ? String(selected.goodsNo || '').trim() : '';

  return (
    <section className="panel lt-inventory">
      <div className="panel-head">
        <div>
          <h2>{summary?'吉客云库存总表':'吉客云库存明细'}</h2>
          <div className="sub">{view.partial?'仅列出变动记录':'库存快照'} · {time(data?.jackyun?.end)}（北京）<span className="lt-synced"> · 同步于 {time(observedAt)}</span></div>
        </div>
        {canSummarize && <div className="seg" role="group" aria-label="库存视图">
          <button type="button" aria-pressed={summary} onClick={()=>setDetails(false)}>按规格汇总</button>
          <button type="button" aria-pressed={details} onClick={()=>setDetails(true)}>分仓明细</button>
        </div>}
        {!summary && !match && view.state === 'ready' && (
          <div className="sub">
            共 {number(view.total)} 条 · 筛选 {number(view.rows.length)} 条
          </div>
        )}
      </div>

      {target && <div className="lt-window">
        <strong>团商品 · {target.name} · {target.warehouse}</strong>
        {match.row && <span>按原绑定核对 · 库存 ID {match.row.quantityId} · {stockRowCheck(data.jackyun, match.row)}</span>}
        {target.jackyun_binding == null && target.sku && <Button kind="plain"
          onClick={()=>go({page:'trade',view:'stock',q:target.sku})}>按原 SKU 搜索</Button>}
        <Button kind="plain" onClick={()=>go({page:'trade',view:'stock'})}>查看全部库存</Button>
      </div>}
      {match?.warning && <div className="lt-window live-warn" role="alert">{match.warning}</div>}
      {view.state === 'ready' && data?.jackyun?.kind==='inventory' && <div
        className={'lt-window '+(data.jackyun.hot_check?.state==='complete'?'sub':'live-warn')}
        role="status">{hotCheckText(data.jackyun)}</div>}
      {view.state === 'ready' && !target && !summary && <div className="sub lt-window">
        <span>{view.partial?'变动起点':'初始化'} {time(data.jackyun.start)}（北京）</span>
        <span>明细按分仓计行，总表预警按规格去重。数量沿用吉客云原值，正品可用无需再减锁定。</span>
        {view.stats.currentMissing>0 && <span>当前库存未提供 {number(view.stats.currentMissing)} 条</span>}
      </div>}
      {stale&&view.state==='ready'&&<div className="lt-tools"><Tag tone="amber">库存时间待复核，或已超过 4 小时</Tag></div>}
      {!target && <div className="lt-tools row">
        <input
          type="search"
          aria-label="搜索库存"
          placeholder="搜名称、货号、条码、规格、仓库、SKU ID"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setFuzzy(false);
            resetPages();
          }}
        />
        <select
          aria-label="选择仓库"
          value={warehouseId}
          disabled={view.state !== 'ready'}
          onChange={(e) => {
            setWarehouseId(e.target.value);
            resetPages();
          }}
        >
          <option value="">全部仓库</option>
          {warehouseId && view.state==='ready' && !view.warehouses.some(w=>w.id===warehouseId)
            && <option value={warehouseId}>所选仓库已无记录</option>}
          {view.warehouses.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name}
            </option>
          ))}
        </select>
        {view.exactFound && <Button kind="link" onClick={()=>{setFuzzy(!fuzzy);resetPages()}}>
          {fuzzy?'正在模糊匹配 · 仅看完整编码':'已匹配完整编码 · 改为模糊搜索'}
        </Button>}
        {view.state === 'ready' && (view.testRows > 0 || excludeTest) &&
          <label className="hx-bar">
            <input type="checkbox" checked={excludeTest} onChange={e=>{setExcludeTest(e.target.checked);resetPages()}}/>
            排除仓名或仓码含“测试”或“test”的记录
          </label>}
        <Button kind="plain" disabled={!hasFilter} onClick={clearFilters}>
          清空筛选
        </Button>
      </div>}

      {view.testRows > 0 && <div className="sub lt-window">
        {excludeTest ? <>已按仓名或仓码排除 {number(view.testRows)} 条，其中可用大于 0 的有 {number(view.testPositive)} 条。</>
          : <>{number(view.stats.positive)} 条可用为正的明细中，有 {number(view.testPositive)} 条疑似测试仓记录。</>}
        仓库用途请另行核实。
      </div>}
      {!target && !summary && view.state === 'ready' && <StockStatusFilter mode={mode} stats={view.stats}
        onChange={(value)=>{setMode(value);setPage(1)}}/>}
      {lost&&<p className="lt-window live-warn" role="alert">已无法唯一确认原分仓记录，请重新核对库存。</p>}
      {view.state === 'error' ? (
        <div className="empty">
          库存数据暂不可读，请重新读取。
        </div>
      ) : view.state === 'unavailable' ? (
        <div className="empty">暂无已同步的吉客云库存数据。</div>
      ) : summary ? (
        <StockOverview rows={view.rows} threshold={threshold} setThreshold={setThreshold}
          select={setSelected} mode={status} setMode={setStatus} page={summaryPage} setPage={setSummaryPage}
          expanded={expanded} setExpanded={setExpanded}/>
      ) : match && !match.row ? null : pageRows.length === 0 ? (
        <div className="empty">{hasFilter ? '当前筛选条件下无匹配库存记录。' : '当前无库存记录。'}</div>
      ) : (
        <>
          {page>totalPages&&<p className="lt-window live-warn" role="status">分仓明细页数已减少，已定位到最后一页。</p>}
          <div className="table-wrap so-list-start" ref={list} tabIndex={-1} role="region" aria-label="分仓明细列表">
            <table>
              <thead>
                <tr>
                  <th>商品 / 条码</th>
                  <th>仓库</th>
                  <th className="num">当前库存</th>
                  <th className="num">锁定</th>
                  <th className="num">正品可用</th>
                  <th>单位</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {pageRows.map((r,i) => {
                  const uq = parseUseQty(r.useQuantity);
                  return (
                    <tr key={stockRowKey(r)+':'+i}>
                      <td>
                        <div className="lt-item">{stockName(r) || '—'}</div>
                        <div className="sub lt-item">
                          {[stockSpec(r), r.goodsNo && `货号 ${r.goodsNo}`, r.skuBarcode && `条码 ${r.skuBarcode}`]
                            .filter(Boolean)
                            .join(' · ') || '—'}
                        </div>
                      </td>
                      <td>
                        <div>{r.warehouseName || r.warehouseCode || r.warehouseId || '—'}</div>
                        {r.ownerName && <div className="sub">货主　{r.ownerName}</div>}
                      </td>
                      <td className="num">{rawQty(r.currentQuantity)}</td>
                      <td className="num">{rawQty(r.lockedQuantity)}</td>
                      <td className="num">
                        {uq === null ? (
                          <>
                            <span>—</span> <Tag>未知</Tag>
                          </>
                        ) : (
                          <>
                            <span>{number(uq)}</span>{' '}
                            {uq < 0 ? <Tag>可用为负</Tag> : uq === 0 ? <Tag>可用为零</Tag> : null}
                          </>
                        )}
                      </td>
                      <td>{stockUnit(r) || '—'}</td>
                      <td>
                        <Button kind="link" onClick={() => setSelected(r)}>
                          核库存
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="hx-pager">
            <Button
              kind="plain"
              disabled={currentPage <= 1}
              onClick={() => jump(currentPage - 1)}
            >
              上一页
            </Button>
            <span className="sub">
              第 {currentPage} / {totalPages} 页（每页 {PAGE_SIZE} 条）
            </span>
            <Button
              kind="plain"
              disabled={currentPage >= totalPages}
              onClick={() => jump(currentPage + 1)}
            >
              下一页
            </Button>
          </div>
        </>
      )}

      {selected && (
        <Drawer
          title="核对库存"
          subtitle={[stockName(selected), stockSpec(selected)].filter(Boolean).join(' · ') || selected.skuBarcode || '—'}
          onClose={() => setSelected(null)}
          footer={
            <div className="hx-bar">
              <Button kind="plain" onClick={() => setSelected(null)}>
                返回列表
              </Button>
              {canReadOrders&&<Button
                kind="primary"
                disabled={!orderQuery || orderQuery.length>100}
                onClick={() => {
                  go({ page: 'trade', view: 'orders', q: orderQuery });
                }}
              >
                按货号查销售明细
              </Button>}
            </div>
          }
        >
          <div className="stack lt-details">
            <div className="sub">库存按仓库、货主、单位分列。这里仅供核对，不修改库存。</div>
            <div><strong>锁定量复核　</strong>{stockRowCheck(data.jackyun,selected)}</div>
            <div><strong>商品名称　</strong>{selected.goodsName || '—'}</div>
            <div><strong>规格　</strong>{stockSpec(selected) || '—'}</div>
            <div><strong>货号　</strong>{selected.goodsNo || '—'}</div>
            <div><strong>条码　</strong>{selected.skuBarcode || '—'}</div>
            <div><strong>SKU ID　</strong>{selected.skuId || '—'}</div>
            <div>
              <strong>仓库　</strong>
              {[selected.warehouseName, selected.warehouseCode && `(${selected.warehouseCode})`]
                .filter(Boolean)
                .join(' ') || selected.warehouseId || '—'}
            </div>
            <div><strong>货主　</strong>{selected.ownerName || selected.ownerId || '—'}</div>
            <div>
              <strong>正品可用　</strong>
              {selectedQty === null ? (
                <>— <Tag>未知</Tag></>
              ) : (
                <>
                  {number(selectedQty)}{' '}
                  {selectedQty < 0 ? <Tag>可用为负</Tag> : selectedQty === 0 ? <Tag>可用为零</Tag> : <Tag>已知</Tag>}
                </>
              )}
            </div>
            <div><strong>当前库存　</strong>{rawQty(selected.currentQuantity)}</div>
            <div><strong>锁定数量　</strong>{rawQty(selected.lockedQuantity)}</div>
            <div><strong>渠道预留　</strong>{rawQty(selected.reserveQuantity)}</div>
            <div className="sub">未提供表示本条快照没有该字段。可用为负时，请核对吉客云分仓库存和锁定日志。</div>
            <div><strong>单位　</strong>{stockUnit(selected) || '—'}</div>
            {countedByPiece(selected)&&<div className="sub">吉客云原单位 {selected.unitName} · 按套装实发子件计数，数量未换算。</div>}
            <div><strong>库存记录 ID　</strong>{selected.quantityId || '—'}</div>
            <div><strong>同步时间　</strong>{observedAt || '—'}</div>
          </div>
        </Drawer>
      )}
    </section>
  );
}

function Stock({route,go,inventory,canReadOrders,memory}){
  if(!inventory.data)return <section className="panel"><Loading result={inventory.loading?null:inventory} retry={inventory.retry} name="库存"/></section>
  return <StockTable key={route.groupItem?'bound:'+route.groupItem.sku:'search:'+(route.q||'')}
    data={inventory.data} go={go} initial={route} canReadOrders={canReadOrders} memory={memory}
    threshold={inventory.threshold} setThreshold={inventory.setThreshold}/>
}

function Selection({day,refresh,retry,go}) {
  const result=useRead('/api/trade/orders?'+new URLSearchParams({
    source:'jackyun',view:'evidence',scope:'completed',group:'product',until:day
  }),refresh)
  const data=result?.data
  return <section className="panel">
    <div className="panel-head">
      <div>
        <h2>选品参考</h2>
        <p className="sub">吉客云 · 下单截至 {day} · 仅统计已完成的同步商品明细，按销售件数取前 10 项，包含赠品。</p>
      </div>
      <Button kind="link" onClick={()=>go({page:'trade',view:'orders'})}>订单明细查询</Button>
    </div>
    {!canRead(data)?<Loading result={result} name="选品参考" retry={retry}/>:<>
      <SalesWindow data={data}/>
      {!data.rows.length?<div className="empty">当前同步范围内没有已完成的销售明细。</div>:
      <div className="table-wrap"><table aria-label="选品参考">
        <thead><tr><th>商品 / 货号</th><th className="num">订单数</th><th className="num">销售件数</th><th className="num">商品销售金额</th><th className="num">分摊后金额</th><th>操作</th></tr></thead>
        <tbody>{data.rows.slice(0,10).map(p=><tr key={p.id}>
          <td className="lt-item">{p.goods_name||'商品名未提供'} {p.gift_lines>0&&<Tag>含赠品 {p.gift_lines} 行</Tag>}<div className="sub">{p.sku||'—'}</div></td>
          <td className="num">{number(p.orders)}</td><td className="num">{number(p.qty)}</td>
          <td className="num">{price(p.sale_cents)}</td><td className="num">{price(p.allocated_cents)}</td>
          <td><Button kind="link" disabled={!p.sku&&!p.goods_name}
            onClick={()=>go({page:'trade',view:'stock',q:p.sku||p.goods_name})}>核库存</Button></td>
        </tr>)}</tbody>
      </table></div>}
    </>}
  </section>
}

function shiftDay(day,n) {
  return new Date(Date.parse(day+'T00:00:00Z')+n*86400000).toISOString().slice(0,10)
}

function GroupPlan({rows,session,go,initial,saved,onSaved}){
  const updated=saved&&rows.find(g=>g.code===saved.code)
  const [showReceipt,setShowReceipt]=useState(Boolean(updated))
  const [editor,setEditor]=useState('')
  const [q,setQ]=useState(updated?'':initial)
  const [company,setCompany]=useState('')
  const [calendar,setCalendar]=useState(()=>{
    const anchor=updated?.starts_at?.slice(0,10)||session.today
    // Initially list all dates, with the initial action day displayed beside both buttons.
    return {anchor,selected:'',actionDay:anchor}
  })
  const {anchor,selected:date,actionDay}=calendar
  const [page,setPage]=useState(()=>updated?Math.floor(rows.indexOf(updated)/PAGE_SIZE):0)
  const [group,setGroup]=useState(updated)
  const needsMeasure=!editor&&group?.items?.some(item=>item.jackyun_binding?.unitName==='ml')
  const stock=useEndpoint(needsMeasure?stockEndpoint:'')
  function edit(mode){setShowReceipt(false);setEditor(mode)}
  function closeDetail(){setShowReceipt(false);setGroup(null)}
  const monday=shiftDay(anchor,-((new Date(anchor+'T00:00:00Z').getUTCDay()+6)%7))
  const dayLabel=actionDay&&actionDay+' 周'+'日一二三四五六'[new Date(actionDay+'T00:00:00Z').getUTCDay()]
  const clients=[...new Set(rows.map(g=>g.client).filter(Boolean))].sort()
  const selected=rows.filter(g=>(!company||g.client===company)&&matches(q,g.code,g.name,g.client,g.brand))
  const inDay=(g,d)=>g.starts_at?.slice(0,10)<=d && g.ends_at?.slice(0,10)>=d
  const visible=date ? selected.filter(g=>inDay(g,date)) : selected
  const canEdit=session.can_edit_groups || ['admin','operations','editor'].includes(session.role)
  function week(step){
    const target=shiftDay(monday,step*7)
    if(target<'1900-01-01'||target>'2099-12-31')return
    setCalendar({anchor:target,selected:'',actionDay:''})
    setPage(0)
  }
  function select(d){
    if(d&&(d<'1900-01-01'||d>'2099-12-31'))return
    setCalendar({anchor:d||anchor,selected:d,actionDay:d})
    setPage(0)
  }
  return <section className="panel hx-plan">
    <div className="between">
      <h2>团次排期 <small>· ERP 登记</small></h2>
      <div className="row">
        <Button onClick={()=>week(-1)} aria-label="上周" disabled={monday<='1900-01-01'}>上周</Button>
        <Button onClick={()=>select(session.today)}>今天</Button>
        <Button onClick={()=>week(1)} aria-label="下周" disabled={shiftDay(monday,7)>'2099-12-31'}>下周</Button>
        <input aria-label="选择开团日期" type="date" value={date} min="1900-01-01" max="2099-12-31"
          onChange={e=>select(e.target.value)}/>
      </div>
    </div>
    <div className="hx-calendar" aria-label="开团日期">
      {Array.from('一二三四五六日',d=><span key={d}>周{d}</span>)}
      {Array.from({length:7},(_,i)=>{
        const d=shiftDay(monday,i)
        const n=selected.filter(g=>inDay(g,d)).length
        return <button key={d} aria-label={d+' · '+n+' 个团次'} aria-pressed={d===date} disabled={d>'2099-12-31'}
          className={d===session.today?'is-today':''} onClick={()=>select(d===date?'':d)}>
          {d.slice(5).replace('-','/')} {n>0&&<small>{n} 团</small>}
        </button>
      })}
    </div>
    <div className="between">
      <div className="row lt-search">
        <input type="search" aria-label="搜索团次" placeholder="团名、团号、客户或品牌" value={q}
          onChange={e=>{setQ(e.target.value);setPage(0)}}/>
        <select aria-label="排期客户" value={company} onChange={e=>{setCompany(e.target.value);setPage(0)}}>
          <option value="">全部客户排期</option>
          {clients.map(c=><option key={c}>{c}</option>)}
        </select>
        {(q||date||company)&&<Button kind="link" onClick={()=>{select('');setQ('');setCompany('')}}>清空筛选</Button>}
      </div>
      <div className="row">
        <span id="ge-day" className={actionDay?'sub':'ge-warn'} role="status">{dayLabel?dayLabel+'（北京）':'请先选择开团日期'}</span>
        <Button disabled={!actionDay} aria-describedby="ge-day" onClick={()=>edit('trial')}>开团前查库存</Button>
        {canEdit&&<Button kind="primary" disabled={!actionDay} aria-describedby="ge-day" aria-label="新建团次"
          onClick={()=>edit('groups')}>{actionDay&&actionDay.slice(5).replace('-','/')+' '}新建团次</Button>}
      </div>
    </div>
    {saved&&!updated&&<p className="live-warn" role="alert">已提交，但当前列表未找到团号 {saved.code}。请重新读取核对，勿重复提交。</p>}
    {visible.length===0?<div className="empty">{rows.length?'当前筛选范围内暂无团次。':'尚未登记 ERP 团次，吉客云销售单未自动归团。'}</div>:<>
      <p className="sub">{date||'全部日期'} · {number(visible.length)} 个团次 · 北京时间</p>
      <div className="table-wrap"><table aria-label="团次列表">
        <thead><tr><th>团次 / 团号</th><th>客户 / 品牌</th><th>档期</th><th>当前状态</th><th className="num">订单数</th></tr></thead>
        <tbody>{visible.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE).map(g=><tr key={g.code} className={g===updated?'ge-updated':''}>
          <td><Button kind="link" onClick={()=>setGroup(g)}>{g.name||g.code}</Button><div className="sub">{g.code}</div></td>
          <td className="lt-item">{g.client}<div className="sub">{g.brand}</div></td>
          <td>{time(g.starts_at)}<div className="sub">至 {time(g.ends_at)}</div></td>
          <td><Tag tone={g.status==='进行中'?'green':'gray'}>{g.status}</Tag></td>
          <td className="num">{number(g.orders)}</td>
        </tr>)}</tbody>
      </table></div>
      {visible.length>PAGE_SIZE&&<div className="hx-pager">
        <Button disabled={!page} onClick={()=>setPage(page-1)}>上一页</Button>
        <span>{page+1} / {Math.ceil(visible.length/PAGE_SIZE)}</span>
        <Button disabled={(page+1)*PAGE_SIZE>=visible.length} onClick={()=>setPage(page+1)}>下一页</Button>
      </div>}
    </>}
    {editor==='trial'&&actionDay&&<StockTrial day={actionDay} groups={rows} onClose={()=>setEditor('')}/>}
    {canEdit&&editor&&editor!=='trial'&&<GroupEditor mode={editor} day={actionDay} group={group}
      groups={rows} onClose={()=>setEditor('')} onSaved={onSaved}/>}
    {group&&!editor&&<Drawer title={group.name} subtitle={group.code} onClose={closeDetail}
      footer={<>
        <Button onClick={closeDetail}>返回列表</Button>
        {canEdit&&<>
          <Button onClick={()=>edit('window')}>调整团期</Button>
          <Button kind="primary" onClick={()=>edit('items')}>添加商品</Button>
        </>}
      </>}>
      <div className="stack lt-details">
        {showReceipt&&group===updated&&<p role="status">{confirmGroupChange(group,saved)
          ?'保存成功，已重新核对团次。':'已提交，但回读信息有差异，请核对当前团次，勿重复提交。'}</p>}
        <strong>{group.client} · {group.brand}</strong>
        <p>{time(group.starts_at)} 至 {time(group.ends_at)}（北京）</p>
        {group.mechanism&&<p>{group.mechanism}</p>}
        <p>下游应收按{stageName(group.ar_node)}确认 · 上游应付按{stageName(group.ap_node)}确认</p>
        <p>ERP 已关联订单 {number(group.orders)} 单 · 已知净销售额 {price(group.sales)}{group.missing_retail>0?' · 部分实付金额未提供':''}</p>
        <h3>团商品</h3>
        {!group.items?.length&&<p className="sub">还没有登记商品。</p>}
        {group.items?.map(item=><div key={item.sku} className="between">
          <div>{item.name}<div className="sub">{item.sku} · {item.warehouse} · {item.owner}</div>
            <div className="sub">标价 {price(item.retail_cents)} · 供货 {price(item.supply_cents)} · 品牌结算 {price(item.cost_cents)}</div>
            {item.jackyun_binding&&<div className="sub">库存 ID {item.jackyun_binding.quantityId} · {boundMeasure(stock.data,item)}</div>}
          </div>
          <Button kind="link" onClick={()=>go({page:'trade',view:'stock',groupItem:{sku:item.sku,name:item.name,warehouse:item.warehouse,jackyun_binding:item.jackyun_binding}})}>{item.jackyun_binding?'核对绑定库存':'按 SKU 查库存'}</Button>
        </div>)}
      </div>
    </Drawer>}
  </section>
}

function Groups(props) {
  // A receipt belongs to one successful submit + readback, never to a later refresh.
  const [receipt,setReceipt]=useState(null)
  const saved=receipt&&receipt.refresh===props.refresh?receipt.change:null
  const setSaved=change=>setReceipt({refresh:props.refresh,change})
  const result=useRead('/api/trade/groups',saved||props.refresh)
  return <>
    {saved&&result?.error&&<p role="alert" className="live-warn">团号 {saved.code} 已提交，请重新读取核对，勿重复提交。</p>}
    {Array.isArray(result?.data?.rows)
      ? <GroupPlan {...props} rows={result.data.rows} saved={saved} onSaved={setSaved}/>
      : <section className="panel"><Loading result={result} name="团次" retry={props.retry}/></section>}
    {props.canReadOrders&&<Selection {...props}/>}
  </>
}

export function LiveTrade({route,go,day,setDay,scopeClient,session,inventory:shared,memory}) {
  const [refresh,setRefresh]=useState(0)
  const fallback=useRef({})
  const canReadOrders=session.agent_feed===true||session.role==='admin'
  const options=canReadOrders?views:views.filter(([key])=>key!=='orders')
  const view=options.some(([key])=>key===route.view)?route.view:'groups'
  const local=useEndpoint(!shared&&view==='stock'?stockEndpoint:'')
  const [threshold,setThreshold]=useState(10)
  const inventory=shared||{...local,threshold,setThreshold}
  const props={route,go,day,setDay,session,canReadOrders,memory:memory??fallback.current,refresh,retry:view==='stock'?inventory.retry:()=>setRefresh(n=>n+1),initial:route.q||''}
  return <div className="stack hx-trade lt-trade">
    <div className="page-heading"><h1>分销</h1>
      <div className="row">
        {view==='stock'&&session.can_refresh_stock&&inventory.job
          ? <StockRefresh job={inventory.job} reload={inventory.retry}/>
          : <Button onClick={props.retry}>重新读取</Button>}
        {view==='groups'&&<Button kind="soft" onClick={()=>go({page:'trade',view:'stock'})}>查库存</Button>}
      </div>
    </div>
    <Tabs label="分销视图" options={options} value={view} onChange={value=>go({page:'trade',view:value})}/>
    {scopeClient&&<p className="sub lt-scope">广告客户「{scopeClient}」未关联分销账套。分销数据单独查询，不按广告客户筛选。</p>}
    {view==='orders'?<SaleLines key={props.initial} {...props}/>:view==='stock'?<Stock {...props} inventory={inventory}/>:<Groups key={JSON.stringify([props.initial,refresh])} {...props}/>}
  </div>
}
