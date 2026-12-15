import {statuses} from './order-reader.js';

// A sales window is a lookup aid. It cannot assign a group, a quota or a stock item.
export async function mountPlanning(page, ui) {
  const {root, api, esc, signal, demo, agentFeed, role} = ui;
  if (!['groups','fulfillment'].includes(page) || demo || !(agentFeed || role === 'admin') ||
      signal?.aborted || !root.isConnected) return;
  const groups = page === 'groups';
  const title = groups ? '排期选品参考' : '归团核对';
  const note = groups ? '按货号和商品名汇总近期更新的销售单。下单日期不代表开团档期。'
                      : '先核对销售单、团期和规格。此处只查销售记录，不自动认领或分配团配额。';
  const tab = ui.tabState || {};
  const state = tab.planning ||= {scope:'other', q:'', offset:0};
  const host = document.createElement('div');
  host.className = 'module-root';
  host.dataset.planning = page;
  host.style.marginBlock = '16px';
  host.innerHTML = `<section class="panel rc-daily rc-overview" aria-label="${title}">
    <div class="rc-bar"><h2>${title} · 吉客云销售单 <span class="badge">只读</span></h2>
      <button type="button" data-refresh>重新读取</button></div>
    <p>${note} 同货号可能有多种规格，仓库可用量不代表团配额。</p>
    <form class="toolbar" role="search" aria-label="${title}">
      <input type="search" name="q" aria-label="搜索销售商品" maxlength="100" autocomplete="off" placeholder="商品名、货号或订单号">
      <select name="scope" aria-label="销售单范围"><option value="other">未完成且未取消</option><option value="completed">已完成</option></select>
      <button type="submit" class="primary">查询</button><button type="button" data-clear>重置</button>
    </form>
    <div role="status"></div><div data-products></div></section>`;
  if (groups) root.after(host);
  else root.before(host);
  const status = host.querySelector('[role=status]');
  const results = host.querySelector('[data-products]');
  const form = host.querySelector('form');
  const {q, scope} = form.elements;
  q.value = state.q;
  scope.value = state.scope;
  let request, timer, selected;
  const link = (view, keyword, label) => {
    if (!keyword) return '';
    const prefix = Array.from(keyword).slice(0,100).join('');
    return '<a class="text-link" href="#'+view+'?q='+encodeURIComponent(prefix)+'">'+
      esc(prefix===keyword ? label : label+'（按前缀）')+'</a>';
  };
  function product(r) {
    const term = r.sku || r.goods_name;
    return ['<b>'+esc(r.goods_name || '无商品名')+'</b><small>'+esc(r.sku || '无货号')+'</small>',
      esc(r.orders),esc(r.qty),
      '<div class="actions"><button type="button" data-detail="'+esc(r.id)+'">查状态</button>'+
        link('orders',term,'查订单')+link('products',term,'核库存')+'</div>'];
  }
  function detail(r) {
    return [link('orders',r.order_no,r.order_no),esc(r.ordered_at),esc(statuses.get(String(r.status)) || '状态码 '+r.status),esc(r.qty)];
  }
  function show(data, offset) {
    if (data.source !== 'jackyun') throw Error();
    if (data.state === 'unavailable') {
      status.textContent = '暂未接入吉客云销售单，无法查看'+title+'。';
      return;
    }
    const {summary, rows, total, limit, next_offset} = data;
    if (!['ready','stale'].includes(data.state) || !data.start || !data.end || !data.observed_at ||
        !Number.isSafeInteger(total) || total<0 || data.offset!==offset || !Array.isArray(rows) ||
        !Number.isSafeInteger(limit) || limit<1 || rows.length!==Math.max(0,Math.min(total-offset,limit)) ||
        next_offset!==(offset+limit<total ? offset+limit : null)) throw Error();
    status.innerHTML = '<p>销售单修改时间（北京，滚动 24 小时） '+esc(data.start)+' 至 '+esc(data.end)+' · 同步于 '+esc(data.observed_at)+'</p>'+
      (data.state==='stale' ? '<p class="rc-gap">同步已超过 24 小时，仅供历史核对。</p>' : '')+
      (data.excluded_orders ? '<p class="rc-gap">有 '+esc(data.excluded_orders)+' 单因删除或资料不全未列入。</p>' : '')+
      (state.scope==='other' ? '<p>排除已完成、已取消及合并拆分单，含在途和未识别状态。件数不代表待发货量。</p>' : '');
    const back = selected ? '<div class="rc-bar"><button type="button" data-back>返回商品</button><p><b>'+esc(selected.name)+'</b></p></div>' : '';
    if (!rows.length) {
      results.innerHTML = back+'<p class="empty">'+(offset ? '同步内容已变化，请返回首页。' :
        state.q ? '没有匹配的销售商品，请核对搜索词或切换状态。' : '该时段没有符合所选状态的销售单，可切换状态。')+'</p>'+
        (offset ? '<button type="button" data-offset="0">首页</button>' : '');
      return;
    }
    const headers = selected ? ['销售单号','下单时间（北京）','销售单状态','件数'] : ['商品 / 货号','订单数','件数','核对'];
    const align = key => ['订单数','件数'].includes(key) ? ' class="num"' : '';
    results.innerHTML = back+'<div class="rc-bar"><div><b>'+total+(selected?' 行':' 组商品')+' · '+esc(summary.orders)+' 单 · '+esc(summary.qty)+' 件</b>'+
      (selected ? '' : '<small>按件数从多到少排列。订单总数按单号去重，跨商品不可相加。</small>')+'</div>'+
      '<div class="actions">'+(offset ? '<button data-offset="'+Math.max(0,offset-limit)+'">上一页</button>' : '')+
      '第 '+(1+Math.floor(offset/limit))+' / '+Math.ceil(total/limit)+' 页'+
      (next_offset===null ? '' : '<button data-offset="'+next_offset+'">下一页</button>')+'</div></div>'+
      '<div class="table-wrap"><table><thead><tr>'+headers.map(k=>'<th'+align(k)+'>'+k+'</th>').join('')+'</tr></thead>'+
      '<tbody>'+rows.map(selected ? detail : product).map(cells=>'<tr>'+cells.map((v,i)=>
        '<td data-label="'+headers[i]+'"'+align(headers[i])+'>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
  }
  function stop() {
    clearTimeout(timer);
    request?.abort();
    request = null;
  }
  async function load(offset=0) {
    stop();
    if (signal?.aborted || !host.isConnected) return;
    if (!selected) state.offset = offset;
    const ac = request = new AbortController();
    results.replaceChildren();
    status.textContent = '正在读取已同步的销售单…';
    const query = new URLSearchParams({source:'jackyun',view:'evidence',group:'product',scope:state.scope,q:state.q,offset});
    if (selected) query.set('detail',selected.id);
    try {
      const data = await api('/api/trade/orders?'+query,{signal:ac.signal});
      if (request===ac && host.isConnected) show(data,offset);
    } catch {
      if (request!==ac || !host.isConnected) return;
      results.replaceChildren();
      status.innerHTML = '<p class="rc-gap">销售单读取失败，请重新读取或检查<a class="text-link" href="#center">平台连接中心</a>。</p>';
    }
  }
  function search() {
    state.q = q.value.trim();
    state.scope = scope.value;
    selected = null;
    return load();
  }
  signal?.addEventListener('abort',()=>{ stop(); host.remove(); },{once:true});
  form.onsubmit = e => { e.preventDefault(); search(); };
  scope.onchange = search;
  q.oninput = e => {
    stop();
    results.replaceChildren();
    status.textContent = '正在筛选…';
    if (!e.isComposing) timer = setTimeout(search,250);
  };
  host.onclick = e => {
    const button = e.target.closest('button');
    if (!button) return;
    if (button.hasAttribute('data-clear')) {q.value=''; scope.value='other'; q.focus(); return search();}
    if (button.hasAttribute('data-refresh')) return search();
    if (button.hasAttribute('data-back')) {selected=null; return load(state.offset);}
    if (button.dataset.offset!=null) return load(Number(button.dataset.offset));
    if (button.dataset.detail) {
      const cell = button.closest('tr').cells[0];
      selected = {id:button.dataset.detail,name:cell.querySelector('b').textContent+' · '+cell.querySelector('small').textContent};
      return load();
    }
  };
  await load(state.offset);
}
