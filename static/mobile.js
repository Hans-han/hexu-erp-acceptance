const icons = {
  refresh:'M20 10a8 8 0 1 0-1 7 M20 4v6h-6',
  next:'M9 6l6 6-6 6',
  ads:'M3 10v5h4l12 5V4L7 10H3 M7 10v5l2 6h3l-1-4 M22 11v2',
  distribution:'M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10 M8 4.5l9 5v4',
  orders:'M5 3h14v18l-3-2-4 2-4-2-3 2z M9 8h6m-6 5h4',
  inventory:'M3 21V9l9-6 9 6v12z M7 21V11h10v10 M7 15h10',
  settlements:'M4 6l14-3v4M4 7h17v14H4z M21 12h-6v4h6',
  dashboard:'M3 3h7v10H3z M14 3h7v6h-7z M3 17h7v4H3z M14 13h7v8h-7z',
};
const icon = key => `<svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[key]}"/></svg>`;
const shortcuts = [['orders','查订单'],['inventory','查库存'],['settlements','查往来'],['dashboard','经营总览']];
const assistants = [['ads','广告助手','查询昨天的广告消耗'],['distribution','分销助手','分销经营汇总']];

export async function renderMobile(ui) {
  const {root,signal,api,esc,money} = ui;
  root.innerHTML='<div class="mx-desk" role="status">正在读取工作台…</div>';
  const [overview,board] = await Promise.allSettled([
    api('/api/dashboard',{signal}),api('/api/trade/orders?board=1',{signal})
  ]);
  if (signal.aborted) return;
  const ads = overview.value?.ads;
  const alerts = Array.isArray(ads?.alerts) ? ads.alerts : null;
  const claims = board.value?.claims;
  const pending = board.value?.pending;
  const count = (href,label,total) => `<a href="#${href}"><span>${label}</span><strong>${Number.isSafeInteger(total)?total.toLocaleString('zh-CN'):'—'}</strong></a>`;
  const row = (href,title,meta) => `<a class="mx-row" href="#${href}"><span><b>${esc(title)}</b><small>${esc(meta)}</small></span>${icon('next')}</a>`;
  const empty = message => `<p class="mx-empty">${message}</p>`;
  const adRows = !alerts ? empty('广告数据未加载，请刷新重试')
    : alerts.length ? alerts.slice(0,3).map(a=>row('ads',a.client,a.message)).join('')
    : empty('暂无余额预警');
  const claimRows = !Array.isArray(claims?.rows) ? empty('订单数据未加载，请刷新重试')
    : claims.rows.length ? claims.rows.slice(0,3).map(c=>row('fulfillment',c.shop+' · '+c.order_no+' / '+c.line_no,c.sku+' × '+c.qty+' · '+c.warehouse)).join('')
    : empty('暂无待认领订单');
  root.innerHTML=`<div class="mx-desk">
    <section class="mx-today">
      <div class="mx-line"><h2>今日重点</h2><span>${esc(overview.value?.today||'')}</span>
      <button type="button" class="mx-refresh" aria-label="刷新工作台">${icon('refresh')}</button></div>
      <div class="mx-counts">${count('ads','余额预警',alerts?.length)}${count('fulfillment','待认领行',claims?.total)}${count('orders?status=待发货','待发货行',pending?.total)}</div>
    </section>
    <nav class="mx-quick" aria-label="常用查询">${shortcuts.map(([key,name])=>`<a href="#${key}">${icon(key)}${name}</a>`).join('')}</nav>
    <div class="mx-pair">${assistants.map(([key,label,question])=>`<button class="mx-ask" type="button" data-agent="${key}">
      ${icon(key)}<span><b>${label}</b><small>${question}</small></span>${icon('next')}</button>`).join('')}</div>
    <div class="mx-pair mx-lists">
      <section><div class="mx-line"><h2>广告预警</h2><a href="#ads">全部账户 ${icon('next')}</a></div>
        ${ads?`<div class="mx-detail"><span>${esc(ads.as_of||ads.date||'昨日')} 消耗</span><b>${esc(money(ads.spend))}</b></div>`:''}
        ${adRows}</section>
      <section><div class="mx-line"><h2>待认领订单</h2><a href="#fulfillment">认领与配额 ${icon('next')}</a></div>
        ${claims?`<a class="mx-detail" href="#board">订单看板<span>查看发货进度 →</span></a>`:''}
        ${claimRows}</section>
    </div>
  </div>`;
  root.querySelector('.mx-refresh').onclick = () => ui.refresh();
  for (const [key,,question] of assistants) {
    root.querySelector(`[data-agent="${key}"]`).onclick = () => ui.openAssistant(key,question);
  }
}
