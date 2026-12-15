// This view reads a local sales snapshot only. The existing trade module owns the ERP ledger.
// oms.trade.fullinfoget tradeStatus. Preserve unrecognized codes as supplied.
export const statuses = new Map(Object.entries({
  1010:'待审核',1020:'审核中',1030:'预售',1050:'待复核',2000:'备货等待',
  2010:'备货等待等补货',2020:'服务等待',2030:'备货等待等生产',2040:'采购等待',3010:'虚拟发货',
  4040:'代销发货待递交',4041:'代销发货已递交',4110:'待发货待递交',4111:'待发货递交中',
  4112:'待发货已递交',4113:'待发货递交失败',4121:'待发货取消中',4122:'待发货已取消',
  4123:'待发货取消失败',4130:'待发货部分发货',5010:'已取消',5020:'已取消被合并',
  5030:'已取消被拆分',6000:'发货在途',9090:'已完成',
}));

export async function mountOrderReader(ui) {
  const {root, role, agentFeed, demo, esc, money, api, signal, params} = ui;
  if (demo || !(agentFeed || role === 'admin') || signal?.aborted || !root.isConnected) return;
  const state = ui.tabState || {};
  const scoped = ['group','group_code','order_no','status'].some(k => params?.get(k));
  if (!scoped && params?.has('q') && state.salesQuery === undefined) {
    state.salesQuery = params.get('q');
    state.salesOffset = 0;
  }
  const host = document.createElement('div');
  host.className = 'module-root';
  host.dataset.orderReader = '';
  host.innerHTML = `<div class="actions" role="group" aria-label="订单数据来源">
      <button type="button" data-source="jackyun" aria-controls="sales-window">吉客云销售单</button>
      <button type="button" data-source="erp" aria-controls="work-panel">ERP 订单台账</button>
    </div>
    <section class="panel tr-panel rc-daily rc-overview" id="sales-window" aria-label="吉客云销售单" hidden>
      <div class="panel-head">
        <div><h2>吉客云销售单 <span class="badge">只读</span></h2>
          <small>按吉客云修改时间筛选，每行对应一条商品明细。商品销售金额、分摊后金额和终端销售金额分别读取，不累加，不作为收款凭证。</small>
        </div>
        <button type="button" data-read="refresh">重新读取</button>
      </div>
      <form class="tr-controls" role="search">
        <input type="search" class="tr-search" maxlength="100" autocomplete="off" aria-label="搜索吉客云销售单" placeholder="搜索订单号、商品名或货号">
        <div class="actions"><button type="submit" class="primary">搜索</button><button type="button" data-read="clear">清空</button></div>
      </form>
      <div role="status"></div>
      <div data-lines></div>
    </section>`;
  root.before(host);
  const windowEl = host.querySelector('section');
  const status = host.querySelector('[role=status]');
  const lines = host.querySelector('[data-lines]');
  const search = host.querySelector('input');
  search.value = state.salesQuery || '';
  let timer, pending;
  function stop() {
    clearTimeout(timer);
    pending?.abort();
    pending = null;
  }
  signal?.addEventListener('abort', () => {
    stop();
    host.remove();
    root.hidden = false;
  }, {once:true});

  function render(data) {
    if (data?.source !== 'jackyun') throw new Error();
    if (data.state === 'unavailable') {
      status.textContent = '吉客云销售单尚未接入。可切换到 ERP 订单台账查看已登记的订单。';
      return;
    }
    const {start, end, observed_at, rows, total, offset, limit, next_offset} = data;
    if (!['ready','stale'].includes(data.state) || !start || !end || !observed_at ||
        !Array.isArray(rows) || !Number.isSafeInteger(total) || total < 0 ||
        !Number.isSafeInteger(offset) || offset < 0 || !Number.isSafeInteger(limit) || limit < 1 ||
        rows.length !== Math.max(0, Math.min(total - offset, limit)) ||
        next_offset !== (offset + limit < total ? offset + limit : null)) throw new Error();
    state.salesOffset = offset;
    const stale = data.state === 'stale';
    status.innerHTML = `<div class="rc-origin">
      ${stale ? '<strong class="rc-gap">数据已过期，来源窗口截止已超过 24 小时，仅供历史查看。</strong><br>' : ''}
      ${data.excluded_orders ? '<strong class="rc-gap">本次同步有 '+esc(data.excluded_orders)+' 单因已删除、删除标志不明或资料不全，未列入明细。</strong><br>' : ''}
      ${data.legacy_amounts ? '<span>旧快照只有终端金额，其他金额待重新同步。</span><br>' : ''}
      修改时间（北京） ${esc(start)} 至 ${esc(end)}<br>同步时间（北京） ${esc(observed_at)}
    </div>`;
    if (!rows.length && !offset) {
      lines.textContent = search.value.trim() ? '同步范围内无匹配的商品明细，请核对关键词。' : '该修改时间范围内没有销售单明细。';
      return;
    }
    const pager = `<div class="panel-head"><span>共 ${total} 行${rows.length ? ' · 第 '+(Math.floor(offset / limit)+1)+' / '+Math.ceil(total / limit)+' 页' : ' · 数据已更新，请返回首页'}</span>
      <div class="actions">
        ${offset ? '<button type="button" data-read="0">首页</button><button type="button" data-read="'+Math.max(0, offset-limit)+'">上一页</button>' : ''}
        ${next_offset === null ? '' : '<button type="button" data-read="'+next_offset+'">下一页</button>'}
      </div></div>`;
    lines.innerHTML = pager + (rows.length ? `<div class="table-wrap"><table aria-label="吉客云销售单商品明细">
      <thead><tr><th>订单号</th><th>商品 / 货号</th><th>下单时间（北京）</th><th>销售单状态</th><th class="num">数量</th><th class="num">商品销售金额</th><th class="num">分摊后金额</th><th class="num">终端销售金额</th></tr></thead>
      <tbody>${rows.map(r => `<tr>
        <td data-label="订单号"><b>${esc(r.order_no)}</b></td>
        <td data-label="商品 / 货号"><span>${esc(r.goods_name || r.sku || '未知')}${r.gift===1?' · 赠品':''}${r.goods_name && r.sku ? '<small>'+esc(r.sku)+'</small>' : ''}</span></td>
        <td data-label="下单时间（北京）">${esc(r.ordered_at || '未知')}</td>
        <td data-label="销售单状态"><span title="${esc(r.status)}">${esc(r.status ? statuses.get(String(r.status)) || '状态码 '+r.status : '未知')}</span></td>
        <td data-label="数量" class="num">${esc(r.qty ?? '未知')}</td>
        <td data-label="商品销售金额" class="num">${r.sale_cents == null ? '未知' : esc(money(r.sale_cents))}</td>
        <td data-label="分摊后金额" class="num">${r.allocated_cents == null ? '未知' : esc(money(r.allocated_cents))}</td>
        <td data-label="终端销售金额" class="num">${r.amount_cents == null ? '未知' : esc(money(r.amount_cents))}</td>
      </tr>`).join('')}</tbody></table></div>` : '');
  }

  async function load(offset=0) {
    stop();
    if (windowEl.hidden || signal?.aborted) return;
    const request = pending = new AbortController();
    state.salesQuery = search.value.trim();
    lines.replaceChildren();
    status.textContent = '正在读取已同步的销售单…';
    const query = new URLSearchParams({source:'jackyun', q:state.salesQuery, offset});
    try {
      const data = await api('/api/trade/orders?'+query, {signal:request.signal});
      if (pending === request && host.isConnected) render(data);
    } catch {
      if (pending === request && host.isConnected) {
        lines.replaceChildren();
        status.textContent = '销售单读取失败，请重新读取或联系管理员检查最近一次同步记录。';
      }
    }
  }

  function select(source) {
    stop();
    const sales = source === 'jackyun';
    state.orderSource = source;
    root.hidden = sales;
    windowEl.hidden = !sales;
    for (const btn of host.querySelectorAll('[data-source]')) {
      const selected = btn.dataset.source === source;
      btn.setAttribute('aria-pressed', String(selected));
      btn.classList.toggle('primary', selected);
    }
    if (sales) return load(state.salesOffset || 0);
  }

  host.addEventListener('click', e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    if (btn.dataset.source) return select(btn.dataset.source);
    const action = btn.dataset.read;
    if (action == null) return;
    if (action === 'clear') {
      search.value = '';
      search.focus();
    }
    load(/^\d+$/.test(action) ? Number(action) : 0);
  });
  host.querySelector('form').onsubmit = e => { e.preventDefault(); load(); };
  search.oninput = e => {
    stop();
    state.salesQuery = search.value;
    state.salesOffset = 0;
    lines.replaceChildren();
    status.textContent = '正在筛选…';
    if (!e.isComposing) timer = setTimeout(load, 250);
  };
  await select(state.orderSource || (scoped ? 'erp' : 'jackyun'));
}
