const LINKS = { supplier: ['#settlements?source=finance', '查看财务'], stock: ['#inventory', '查看库存'], jackyun: ['#orders', '订单详情'], qianchuan_spend: ['#ads', '查看消耗'] };
const EV_STATE = { ready: '正常', stale: '更新延迟', error: '读取失败', unavailable: '暂不可用' };
const CSS = `.dist-mod,.dist-mod *{box-sizing:border-box}
.dist-mod{background:#f0f6f3;border:1px solid #d8e5de;border-radius:10px;padding:10px 14px;margin-bottom:12px;color:#113d35;font-size:13px}
.dist-mod .panel-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px}
.dist-mod .dist-title{font-weight:700;font-size:14px;display:flex;flex-wrap:wrap;align-items:center;gap:6px}
.dist-mod .dist-meta{font-size:12px;color:#3f624d;font-weight:400}
.dist-mod .dist-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.dist-mod .dist-btn{background:#e2f6ea;border:1px solid #bcd5ca;color:#145d50;border-radius:6px;padding:4px 10px;font-size:12px;cursor:pointer;min-height:28px}
.dist-mod .dist-btn:hover{background:#d0f0dd}
.dist-mod .dist-link{color:#0b6354;text-decoration:none;font-size:12px;font-weight:600}
.dist-mod .dist-link:hover{text-decoration:underline}
.dist-mod .dist-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.dist-mod .dist-card{background:#fff;border:1px solid #dfe9e4;border-radius:8px;padding:8px 10px;min-width:0}
.dist-mod .dist-lbl{font-size:12px;color:#4b6b57;display:flex;justify-content:space-between;gap:4px;overflow-wrap:anywhere}
.dist-mod .dist-val{font-size:17px;font-weight:700;color:#113d35;margin:2px 0;overflow-wrap:anywhere}
.dist-mod .dist-sub{font-size:12px;color:#5c7a67;overflow-wrap:anywhere}
.dist-mod .dist-tag{display:inline-block;padding:1px 6px;border-radius:999px;font-size:12px;font-weight:600;background:#dcfce7;color:#145d50}
.dist-mod .dist-warn{background:#fef3c7;color:#92400e}
.dist-mod .dist-err{background:#fee2e2;color:#991b1b}
.dist-mod .dist-banner{background:#fffbeb;border:1px solid #fde68a;color:#92400e;border-radius:6px;padding:6px 10px;margin-bottom:8px;font-size:12px}
.dist-mod .table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
.dist-mod table{width:100%;border-collapse:collapse;font-size:12px;background:#fff;border-radius:8px;overflow:hidden}
.dist-mod th,.dist-mod td{padding:7px 8px;border-bottom:1px solid #e6f4eb;text-align:left;white-space:nowrap}
.dist-mod th{background:#eaf8ef;color:#145d50;font-weight:600}
@media(max-width:760px){.dist-mod .dist-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:355px){.dist-mod .dist-grid{grid-template-columns:1fr}}`;
function ensureStyle() {
  if (document.getElementById('dist-mod-css')) return;
  const s = document.createElement('style'); s.id = 'dist-mod-css'; s.textContent = CSS; document.head.appendChild(s);
}
export async function mountDistribution(page, ui) {
  if (!ui?.root || ui.demo || (!ui.agentFeed && ui.role !== 'admin' && !(page==='jobs' && ui.role==='finance')) || (page !== 'dashboard' && page !== 'jobs')) return;
  const { root, api, esc, money, signal } = ui;
  if (signal?.aborted) return;
  ensureStyle();
  const e = v => esc(v == null ? '' : String(v));
  const num = v => (typeof v === 'number' && Number.isSafeInteger(v) ? e(v) : '未知');
  const amt = v => (typeof v === 'number' && Number.isSafeInteger(v) ? e(money(v)) : '未知');
  const txt = v => (v == null || v === '' ? '未知' : e(v));
  const tag = (s, ok) => (s === '读取失败' || s === 'error' || s === 'unavailable' || ok === false ? 'dist-tag dist-err' : s === '更新延迟' || s === 'stale' ? 'dist-tag dist-warn' : 'dist-tag');
  const pick = r => (Array.isArray(r?.live_sources) ? r.live_sources : []).filter(x => x && Object.hasOwn(LINKS,x.channel));
  const box = document.createElement('section');
  box.className = 'panel dist-mod';
  box.innerHTML = '<div class="panel-head"><span class="dist-title">正在读取分销数据…</span></div>';
  if (page==='jobs' && ui.agentFeed && ui.role==='viewer') {
    const details=document.createElement('details');
    details.className='panel';
    details.innerHTML='<summary>ERP 导入、报表与任务记录</summary>';
    details.append(...root.childNodes);
    root.append(details);
  }
  root.prepend(box);
  let seq = 0, ac = null;
  signal?.addEventListener('abort', () => ac?.abort(), { once: true });
  const renderDash = (intRes, evRes) => {
    const intOk = intRes?.status === 'fulfilled', evOk = evRes?.status === 'fulfilled';
    const stock = intOk ? pick(intRes.value).find(x => x.channel === 'stock') : null;
    const ev = evOk && evRes.value ? evRes.value : null;
    const omitted=ev?.excluded_orders>0 ? `<span class="dist-tag dist-warn">另有 ${num(ev.excluded_orders)} 单未列入</span>` : "";
    const st = !evOk ? '<span class="dist-tag dist-err">订单读取失败</span>' : ev?.state && ev.state !== 'ready' ? `<span class="${tag(ev.state)}">${e(EV_STATE[ev.state] || ev.state)}</span>` : '';
    const win = ev?.start || ev?.end ? `${txt(ev.start)} 至 ${txt(ev.end)}` : '按修改时间取数';
    const unk = ev?.completed?.unknown_amounts ? ` · ${num(ev.completed.unknown_amounts)} 行缺金额` : '';
    const stSub = !intOk ? '<span class="dist-tag dist-err">读取失败</span>' : stock ? `<span class="${tag(stock.state, stock.ok)}">${txt(stock.state)}</span> ${txt(stock.as_of)}` : '暂无库存源';
    return `<div class="panel-head"><div class="dist-title">吉客云分销<span class="dist-meta">销售单按修改时间统计 · 北京时间</span>${st}${omitted}</div><div class="dist-actions"><a class="dist-link" href="#settlements">销售核对</a><a class="dist-link" href="#products">商品资料</a><button type="button" class="dist-btn" data-act="refresh">刷新</button></div></div><div class="dist-grid">` +
      `<div class="dist-card"><div class="dist-lbl"><span>销售单数（含取消）</span><a class="dist-link" href="#orders">明细</a></div><div class="dist-val">${ev ? num(ev.summary?.orders) : '读取失败'}</div><div class="dist-sub">${ev ? win : '订单接口异常，不影响库存'}</div></div>` +
      `<div class="dist-card"><div class="dist-lbl"><span>已完成订单</span></div><div class="dist-val">${ev ? num(ev.completed?.orders) : '未知'}</div><div class="dist-sub">${ev ? `取消 ${num(ev.cancelled?.orders)} · 同步 ${txt(ev.observed_at)}` : '按修改时间取数'}</div></div>` +
      `<div class="dist-card"><div class="dist-lbl"><span>已完成订单的终端金额</span></div><div class="dist-val">${ev ? amt(ev.completed?.amount_cents) : '未知'}</div><div class="dist-sub">未核对实际收款${unk}</div></div>` +
      `<div class="dist-card"><div class="dist-lbl"><span>库存记录</span><a class="dist-link" href="#inventory">查看库存</a></div><div class="dist-val">${intOk ? (stock ? `${num(stock.count)}` : '未知') : '读取失败'}</div><div class="dist-sub">${stSub}</div></div></div>`;
  };
  const renderJobs = intRes => {
    const intOk = intRes?.status === 'fulfilled', list = intOk ? pick(intRes.value) : [];
    const warn = !intOk || list.some(x => !x.ok || x.state === '更新延迟' || x.state === '读取失败');
    const rows = !intOk ? '<tr><td colspan="6">接口读取失败，不影响下方 ERP 导入任务</td></tr>' : !list.length ? '<tr><td colspan="6">暂无可展示的采集任务</td></tr>' : list.map(x => {
      const lk = LINKS[x.channel], bad = x.ok === false && x.state === '已同步' ? ' (异常)' : '';
      return `<tr><td><a class="dist-link" href="${lk[0]}">${txt(x.name || x.channel)}</a></td><td><span class="${tag(x.state, x.ok)}">${txt(x.state)}${bad}</span></td><td>${num(x.count)}${x.unit ? ' ' + e(x.unit) : ''}</td><td>${txt(x.as_of)}</td><td>${txt(x.checked_at)}</td><td><a class="dist-link" href="${lk[0]}">${lk[1]}</a></td></tr>`;
    }).join('');
    const tip = warn ? `<div class="dist-banner">${!intOk ? '采集状态读取失败，请稍后刷新或前往连接中心核查。' : '部分数据更新延迟或读取失败，请到连接中心查看。'}</div>` : '';
    return `<div class="panel-head"><div class="dist-title">平台自动采集<span class="dist-meta">显示最近一次同步结果，点击来源查看明细</span></div><div class="dist-actions"><a class="dist-link" href="#center">连接中心</a><button type="button" class="dist-btn" data-act="refresh">刷新</button></div></div>${tip}<div class="table-wrap"><table><thead><tr><th>采集任务</th><th>状态</th><th>数据量</th><th>数据截至</th><th>检查时间</th><th>明细</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  };
  const load = async () => {
    if (signal?.aborted) return;
    const id = ++seq;
    ac?.abort(); ac = new AbortController();
    const btn = box.querySelector('[data-act="refresh"]');
    if (btn) btn.textContent = '刷新中…';
    const tasks = [api('/api/integrations', { signal: ac.signal })];
    if (page === 'dashboard') tasks.push(api('/api/trade/orders?source=jackyun&view=evidence', { signal: ac.signal }));
    const [intRes, evRes] = await Promise.allSettled(tasks);
    if (id !== seq || signal?.aborted || !box.isConnected) return;
    box.innerHTML = page === 'dashboard' ? renderDash(intRes, evRes) : renderJobs(intRes);
  };
  box.addEventListener('click', ev => { if (ev.target?.closest?.('[data-act="refresh"]')) load(); });
  await load();
}
