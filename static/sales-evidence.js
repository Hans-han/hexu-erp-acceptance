import {statuses} from './order-reader.js';
import {financeEvidence} from './finance-evidence.js';

// Read-only sales evidence and the posted ledger are independent views.
export async function mountSalesEvidence(page, ui) {
  const {root, role, agentFeed, demo, esc, money, api, signal, params} = ui;
  const canReadSales = role!=='finance' && (agentFeed || role==='admin');
  if (!['settlements','supplier'].includes(page) || demo || !(canReadSales || role==='finance') ||
      signal?.aborted || !root.isConnected) return;
  const supplier = page === 'supplier';
  const ledger = supplier ? '品牌结算原单' : 'ERP 往来台账';
  const hasLedger = root.dataset.ledger === 'ready';
  const tab = ui.tabState || {};
  const group = supplier ? 'product' : 'status';
  const state = tab.evidence ||= {q:params?.get('q') || '', scope:'all', offset:0};
  const host = document.createElement('div');
  host.className = 'module-root';
  host.dataset.financeHost = page;
  if(canReadSales) host.dataset.salesEvidence = group;
  const heading = supplier ? '按商品核对销售单' : '按订单状态核对销售单';
  host.innerHTML = '<div class="toolbar" role="group" aria-label="对账数据来源">'+
    '<button type="button" data-source="finance" aria-controls="finance-evidence">吉客云财务</button>'+
    (canReadSales?'<button type="button" data-source="jackyun" aria-controls="sales-evidence">吉客云销售单</button>':'')+
    '<button type="button" data-source="erp" aria-controls="work-panel">'+ledger+'</button></div>'+
    '<section id="sales-evidence" class="panel rc-daily rc-overview" hidden>'+
    '<div class="rc-bar"><h2>'+heading+' <span class="badge">只读</span></h2>'+
    '<button type="button" data-read="refresh">重新读取</button></div>'+
    '<p>'+(supplier?'按货号和商品名称分组，同一订单可包含多种商品，组间订单数不能相加。点击明细查原销售单。':
        '按订单号去重。商品销售金额和分摊后金额分别汇总，不相加，不作为收款凭证。')+'</p>'+
    '<p>'+(supplier?'商品销售金额和分摊后金额均不能替代品牌结算价。':'')+
    (hasLedger?'请切换到「'+ledger+'」查看已登记记录。':'收付和结算记录请分别查阅「吉客云财务」与「'+ledger+'」。')+'</p>'+
    '<form class="rc-filters" role="search"><label>搜索销售单<input type="search" name="q" maxlength="100" aria-label="搜索销售单" autocomplete="off" placeholder="订单号、商品名或货号"></label>'+
    '<select name="scope" aria-label="销售单状态范围"><option value="all">全部状态（含取消）</option>'+
    '<option value="completed">已完成</option><option value="cancelled">已取消及合并拆分</option><option value="other">其他状态</option></select>'+
    '<button type="submit" class="primary">查询</button><button type="button" data-read="clear">重置</button></form>'+
    '<div role="status"></div><div data-evidence></div></section>';
  root.before(host);
  const panel = host.querySelector('section');
  if(!canReadSales) panel.remove();
  const finance = financeEvidence(host,page,ui);
  const status = panel.querySelector('[role=status]');
  const results = panel.querySelector('[data-evidence]');
  const form = panel.querySelector('form');
  const {q, scope} = form.elements;
  q.value = state.q;
  scope.value = state.scope;
  let pending, timer, detail = '', title = '', previous = 0;
  const label = code => statuses.get(code) || '状态码 '+code;
  const product = r => (r.goods_name || '无商品名')+' · '+(r.sku || '无货号');
  const name = r => supplier ? product(r) : label(r.status);
  const cash = (r, key='sale_cents', unknown='unknown_sales') => r[key] == null ?
    (r[unknown] ? '缺 '+r[unknown]+' 行金额' : '金额未知') : money(r[key]);
  const amounts = r => [esc(cash(r)),esc(cash(r,'allocated_cents','unknown_allocated')),esc(cash(r,'amount_cents','unknown_amounts'))];
  const headers = supplier ? '商品 / 货号' : '销售单状态';
  function row(r) {
    if (detail) {
      const id = r.order_no.length<=100 ? '<a class="text-link" href="#orders?q='+encodeURIComponent(r.order_no)+'">'+esc(r.order_no)+'</a>' : esc(r.order_no);
      return [id, esc(product(r))+(r.gift===1?' · 赠品':''), esc(r.ordered_at), esc(label(r.status)), esc(r.qty), ...amounts(r)];
    }
    return ['<b>'+esc(name(r))+'</b>',esc(r.orders),esc(r.lines),esc(r.qty),...amounts(r),
      '<button type="button" data-detail="'+esc(r.id)+'">查明细</button>'];
  }
  function render(data) {
    if (data.source!=='jackyun') throw Error();
    if (data.state==='unavailable') {
      status.textContent = '吉客云销售单尚未接入。可切换到「'+ledger+'」查看已登记记录。';
      return;
    }
    const {summary,rows,total,offset,limit,next_offset} = data;
    if (!['ready','stale'].includes(data.state) || !data.start || !data.end ||
        !data.observed_at || !Array.isArray(rows) || !Number.isSafeInteger(total) || total<0 ||
        offset!==state.offset || !Number.isSafeInteger(limit) || limit<1 ||
        rows.length!==Math.max(0,Math.min(total-offset,limit)) ||
        next_offset!==(offset+limit<total?offset+limit:null)) throw Error();
    status.innerHTML = '<p>吉客云修改时间（北京） '+esc(data.start)+' 至 '+esc(data.end)+' · 同步于 '+esc(data.observed_at)+'</p>'+
      (data.legacy_amounts?'<p>旧快照只有终端金额，其他金额待重新同步。</p>':'')+
      (data.state==='stale'?'<p class="rc-gap">同步已超过 24 小时，仅供历史核对。</p>':'')+
      (data.excluded_orders?'<p class="rc-gap">有 '+esc(data.excluded_orders)+' 单因删除或资料不全未列入。</p>':'')+
      (scope.value==='all' && !detail && summary.lines?
        '<p>已完成 '+esc(data.completed.orders)+' 单，已取消、合并或拆分 '+esc(data.cancelled.orders)+' 单。可按状态筛选，取消单不计入已完成。</p>':'');
    const back = detail ? '<div class="rc-bar"><button type="button" data-read="back">返回汇总</button><b>'+esc(title)+'</b></div>' : '';
    if (!rows.length) {
      results.innerHTML = back+'<p class="empty">'+(offset?'同步内容已变化，请返回首页。':q.value || scope.value!=='all' || detail?'没有符合当前条件的销售明细。':'这段修改时间内没有可核对的销售明细。')+'</p>'+
        (offset?'<button data-offset="0">首页</button>':'');
      return;
    }
    const columns = detail ? ['订单号','商品 / 货号','下单时间（北京）','状态','件数','商品销售金额','分摊后金额','终端销售金额'] : [headers,'订单数','明细行','件数','商品销售金额','分摊后金额','终端销售金额','明细'];
    const align = i => columns[i].match(/订单数|明细行|件数|金额/) ? ' class="num"' : '';
    const totals = [['匹配订单',summary.orders],['商品销售金额'+(scope.value==='all'&&(!detail||supplier)?'（含取消）':''),cash(summary)],['匹配商品行',summary.lines],['件数',summary.qty]];
    results.innerHTML = back+'<div data-summary>'+totals.map(([k,v])=>'<div>'+k+'<strong>'+esc(v)+'</strong></div>').join('')+'</div>'+
      '<div class="rc-bar"><b>共 '+total+(detail?' 行':' 组')+'</b><div class="actions">'+
      (offset?'<button data-offset="0">首页</button><button data-offset="'+Math.max(0,offset-limit)+'">上一页</button>':'')+
      '第 '+(1+Math.floor(offset/limit))+' / '+Math.ceil(total/limit)+' 页'+
      (next_offset===null?'':'<button data-offset="'+next_offset+'">下一页</button>')+'</div></div>'+
      '<div class="table-wrap"><table><thead><tr>'+columns.map((c,i)=>'<th'+align(i)+'>'+c+'</th>').join('')+'</tr></thead>'+
      '<tbody>'+rows.map(r=>'<tr>'+row(r).map((v,i)=>'<td data-label="'+columns[i]+'"'+align(i)+'>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
  }

  function stop() {
    clearTimeout(timer);
    pending?.abort();
    pending=null;
  }
  async function load(offset=0) {
    stop();
    if (panel.hidden || !host.isConnected || signal?.aborted) return;
    const request = pending = new AbortController();
    state.offset = offset;
    results.replaceChildren();
    status.textContent = '正在核对已同步的销售单…';
    const query = new URLSearchParams({source:'jackyun',view:'evidence',group,scope:state.scope,q:state.q,offset});
    if(detail) query.set('detail',detail);
    try {
      const data = await api('/api/trade/orders?'+query,{signal:request.signal});
      if(request===pending && host.isConnected) render(data);
    } catch {
      if(request===pending && host.isConnected) {
        results.replaceChildren();
        status.textContent = '销售单读取失败，请重新读取或核对平台连接中心的同步状态。';
      }
    }
  }
  function search() {
    state.q=q.value.trim();
    state.scope=scope.value;
    detail='';
    return load();
  }
  function choose(source,initial) {
    stop();
    finance.hide();
    if(!canReadSales && source==='jackyun') source='finance';
    state.source=source;
    root.hidden = source!=='erp';
    panel.hidden = source!=='jackyun';
    for(const btn of host.querySelectorAll('[data-source]')) {
      const selected = btn.dataset.source===source;
      btn.classList.toggle('primary',selected);
      btn.setAttribute('aria-pressed',String(selected));
    }
    if(source==='finance') return finance.show(initial);
    if(!panel.hidden) return load(state.offset);
  }
  form.onsubmit=e=>{e.preventDefault();search();};
  q.oninput=e=>{
    stop();
    state.q=q.value;
    state.offset=0;
    detail='';
    status.textContent='正在筛选…';
    results.replaceChildren();
    if(!e.isComposing) timer=setTimeout(search,250);
  };
  scope.onchange=search;
  host.onclick=e=>{
    const btn=e.target.closest('button');
    if(!btn) return;
    if(btn.dataset.source) return choose(btn.dataset.source);
    if(btn.dataset.detail) {
      title=btn.closest('tr').querySelector('b').textContent;
      detail=btn.dataset.detail;
      previous=state.offset;
      return load();
    }
    if(btn.dataset.offset!=null) return load(Number(btn.dataset.offset));
    if(btn.dataset.read==='clear') {q.value='';scope.value='all';q.focus();return search();}
    if(btn.dataset.read==='back') {detail='';return load(previous);}
    if(btn.dataset.read==='refresh') return search();
  };
  signal?.addEventListener('abort',()=>{
    if(detail) state.offset=previous;
    stop();
    host.remove();
    root.hidden=false;
  },{once:true});
  const scoped = params?.get('brand') || params?.get('as_of');
  if(params?.get('source')==='finance') {
    const initial=await finance.preferred();
    if(!signal?.aborted && host.isConnected) return choose('finance',initial);
    return;
  }
  if(state.source) return choose(state.source);
  if(scoped || hasLedger && !state.q) return choose('erp');
  if(!state.q || !canReadSales){
    const initial=await finance.preferred();
    if(signal?.aborted || state.source || !host.isConnected) return;
    if(!canReadSales || (initial?.state==='ready' && initial.total>0)) return choose('finance',initial);
  }
  return choose('jackyun');
}
