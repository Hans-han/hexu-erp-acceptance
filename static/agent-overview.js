import { matches } from './reconcile-search.js';

const clip = (s, n = 26) => {
  const t = String(s ?? '');
  return t.length > n ? t.slice(0, n) + '…' : t;
};

export async function renderAgent(ui, page = 'dashboard') {
  if (page==='statements') {
    const {renderMonth}=await import('./agent-month.js');
    if (!ui.signal?.aborted) await renderMonth(ui);
    return;
  }
  const { root, api, esc, money, signal, params, tabState } = ui;
  const st = tabState || {};
  const title = {dashboard:'千川经营总览', agency:'客户消耗明细', ads:'广告账户消耗', statements:'客户月内消耗核对', mobile:'千川日耗速览',board:'千川消耗看板'}[page];
  const isAccountView = page === 'ads' || page === 'mobile';
  const param = key => params?.get ? params.get(key) : params?.[key];
  let day = st.day ?? param('day') ?? param('date') ?? '';
  let q = st.q ?? param('q') ?? param('account') ?? param('client') ?? '';
  const expanded = st.expanded instanceof Set ? st.expanded : (st.expanded = new Set());
  let data = null, seq = 0, ac = null;
  signal?.addEventListener('abort', () => ac?.abort(), {once:true});

  const fmt = v => (v == null ? '—' : esc(money(v)));
  const sum = (list, k) => {
    let total = 0;
    for (const r of list) {
      if (!Number.isSafeInteger(r[k]) || !Number.isSafeInteger(total + r[k])) return null;
      total += r[k];
    }
    return total;
  };
  const rcHref = (d, acc = '') => {
    const qs = [d && 'day=' + encodeURIComponent(d), acc && 'account=' + encodeURIComponent(acc)].filter(Boolean).join('&');
    return '#reconcile' + (qs ? '?' + qs : '');
  };

  root.innerHTML = `<section class="panel rc-daily rc-overview">
    <div class="rc-bar">
      <div><h2>${title}</h2><small>千川代理商报表 · 全域与竞价不可相加。月内累计只含所列账户已报日，钱包余额和实结返点待接入。</small></div>
      <div class="rc-actions">
        <input type="date" data-act="day" value="${esc(day)}" aria-label="选择日期">
        <button type="button" data-act="latest" disabled>最近有数据</button>
        <a data-act="reconcile" href="${esc(rcHref(day))}">千川日耗核对</a>
      </div>
    </div>
    <div class="rc-filters">
      <label>搜索客户或投放账户<input type="search" data-act="q" autocomplete="off" value="${esc(q)}" placeholder="客户名、公司编号、投放名称或账户 ID"></label>
      <button type="button" data-act="clear" ${q ? '' : 'hidden'}>清空搜索</button>
    </div>
    <div data-body><p class="rc-hint">加载中…</p></div>
  </section>`;

  const dayEl = root.querySelector('[data-act="day"]');
  const latestEl = root.querySelector('[data-act="latest"]');
  const linkEl = root.querySelector('[data-act="reconcile"]');
  const bodyEl = root.querySelector('[data-body]');
  const searchEl = root.querySelector('[data-act="q"]');
  const clearEl = root.querySelector('[data-act="clear"]');

  const renderBody = () => {
    if (!data) return;
    const curDay = data.day || day || '';
    const allRows = Array.isArray(data.rows) ? data.rows : [];
    const rows = (q ? allRows.filter(r => matches(r, q)) : allRows).slice().sort((a, b) => (Number(b.cost_cents) || 0) - (Number(a.cost_cents) || 0));
    const has = rows.length > 0;
    const active = rows.filter(r => (Number(r.cost_cents) || 0) > 0 || (Number(r.bid_cents) || 0) > 0).length;
    const byCompany = new Map();
    for (const r of rows) {
      const key = String(r.company_id || 'name:' + (r.customer || ''));
      let g = byCompany.get(key);
      if (!g) byCompany.set(key, g = {key, company_id:r.company_id, customer:r.customer || '未归属客户', items:[], mismatch:false});
      g.items.push(r);
      if (r.mismatch) g.mismatch = true;
    }
    const showClients = page === 'ads' && st.showClients === true;
    const count = `客户数<strong>${allRows.length ? byCompany.size : '—'}</strong>`;
    const companyCard = page === 'ads'
      ? `<button type="button" data-act="clients" aria-controls="rc-client-list" aria-expanded="${showClients}" ${!allRows.length && !showClients ? 'disabled' : ''}>${count}<span>${showClients ? '收起名单' : '查看名单'}</span></button>`
      : `<div>${count}</div>`;
    const cards = `<div data-summary>
      <div>当日全域消耗<strong>${has ? fmt(sum(rows, 'cost_cents')) : '—'}</strong></div>
      <div>当日竞价消耗<strong>${has ? fmt(sum(rows, 'bid_cents')) : '—'}</strong></div>
      <div>当日有消耗户数 / 总数<strong>${has ? `${active} / ${rows.length}` : '—'}</strong></div>
      ${companyCard}
    </div>`;

    let content = `<p class="rc-hint">${allRows.length ? '无匹配记录' : '当天没有已同步记录，请选择其他日期。'}</p>`;
    if (has && isAccountView && !showClients) {
      content = `<table><thead><tr><th>投放账户</th><th>客户</th><th class="num">当日全域</th><th class="num">当日竞价</th><th class="num">月内已报全域</th></tr></thead><tbody>${rows.map(r => `<tr>
        <td data-label="投放账户"><a href="${esc(rcHref(r.day || curDay, r.advertiser_id))}" title="${esc(r.advertiser_name)}">${esc(clip(r.advertiser_name || r.advertiser_id))}</a><small>${esc(r.advertiser_id)}</small></td>
        <td data-label="客户"><span title="${esc(r.customer)}">${esc(clip(r.customer || '—', 20))}</span>${r.mismatch ? '<small class="rc-gap">归属待核</small>' : ''}</td>
        <td class="num" data-label="当日全域">${fmt(r.cost_cents)}</td>
        <td class="num" data-label="当日竞价">${fmt(r.bid_cents)}</td>
        <td class="num" data-label="月内已报全域">${fmt(r.month_cost_cents)}${r.reported_days != null ? `<small>已报 ${esc(r.reported_days)} 天</small>` : ''}</td>
      </tr>`).join('')}</tbody></table>`;
    } else if (has) {
      const groups = [...byCompany.values()];
      for (const g of groups) g.cost = sum(g.items, 'cost_cents');
      groups.sort((a, b) => b.cost - a.cost);
      content = `<table><thead><tr><th>客户名</th><th class="num">账户数</th><th class="num">当日全域</th><th class="num">当日竞价</th><th class="num">月内已报全域</th><th>明细</th></tr></thead><tbody>${groups.map(g => {
        const open = expanded.has(g.key);
        const sub = open ? g.items.map(r => `<tr class="rc-sub">
          <td data-label="投放账户"><a href="${esc(rcHref(r.day || curDay, r.advertiser_id))}" title="${esc(r.advertiser_name)}">${esc(clip(r.advertiser_name || r.advertiser_id))}</a><small>${esc(r.advertiser_id)}</small></td>
          <td class="num" data-label="归属状态">${r.mismatch ? '<span class="rc-gap">归属待核</span>' : '—'}</td>
          <td class="num" data-label="当日全域">${fmt(r.cost_cents)}</td>
          <td class="num" data-label="当日竞价">${fmt(r.bid_cents)}</td>
          <td class="num" data-label="月内已报全域">${fmt(r.month_cost_cents)}${r.reported_days != null ? `<small>已报 ${esc(r.reported_days)} 天</small>` : ''}</td>
          <td data-label="核对"><a href="${esc(rcHref(r.day || curDay, r.advertiser_id))}">核对</a></td>
        </tr>`).join('') : '';
        return `<tr>
          <td data-label="客户名"><b>${esc(g.customer)}</b>${g.company_id ? `<small>${esc(g.company_id)}${g.mismatch ? ' · <span class="rc-gap">归属待核</span>' : ''}</small>` : ''}</td>
          <td class="num" data-label="账户数">${g.items.length}</td>
          <td class="num" data-label="当日全域">${fmt(g.cost)}</td>
          <td class="num" data-label="当日竞价">${fmt(sum(g.items, 'bid_cents'))}</td>
          <td class="num" data-label="月内已报全域">${fmt(sum(g.items, 'month_cost_cents'))}</td>
          <td data-label="明细"><div class="rc-actions"><button type="button" data-toggle="${esc(g.key)}" aria-expanded="${open}" aria-label="${open ? '收起' : '查看'}${esc(g.customer)}的账户明细">${open ? '收起' : '查明细'}</button></div></td>
        </tr>${sub}`;
      }).join('')}</tbody></table>`;
    }
    const heading = showClients ? `<div class="rc-client-heading">
      <div><h3>客户名单</h3><small role="status">${esc(curDay)}${allRows.length ? ` · ${byCompany.size} 家客户 · ${rows.length} 个账户 · ${q.trim() ? '仅汇总匹配的账户' : '按公司编号汇总'}` : ''}</small></div>
      <button type="button" data-act="clients">返回账户列表</button>
    </div>` : '';
    bodyEl.innerHTML = `${cards}<div id="rc-client-list">${heading}<div class="table-wrap">${content}</div></div>`;
  };

  const load = async targetDay => {
    const id = ++seq;
    ac?.abort();
    ac = new AbortController();
    data = null;
    bodyEl.innerHTML = '<p class="rc-hint">加载中…</p>';
    try {
      const res = await api('/api/reconcile' + (targetDay ? '?day=' + encodeURIComponent(targetDay) : ''), { signal: ac.signal });
      if (id !== seq || signal?.aborted) return;
      if(res?.source!=='qianchuan_agent')throw Error('未读取到千川代理商数据，请重新登录。');
      data = res;
      day = st.day = data.day || targetDay || '';
      dayEl.value = day;
      linkEl.href = rcHref(day);
      latestEl.disabled = false;
      latestEl.textContent = data.latest_day ? `最近有数据 (${data.latest_day})` : '最近有数据';
      renderBody();
    } catch (err) {
      if (err?.name === 'AbortError' || id !== seq || signal?.aborted) return;
      latestEl.disabled = false;
      bodyEl.innerHTML = `<p class="rc-hint rc-gap">${esc(err?.message || '加载失败')}</p>`;
    }
  };

  root.addEventListener('input', e => {
    if (e.target === searchEl) { q = st.q = searchEl.value; clearEl.hidden = !q; renderBody(); }
  }, { signal });
  root.addEventListener('change', e => {
    if (e.target.dataset.act === 'day') load(e.target.value);
  }, { signal });
  root.addEventListener('click', e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    if (btn.dataset.act === 'latest') load('');
    if (btn.dataset.act === 'clear') {
      q = st.q = searchEl.value = '';
      clearEl.hidden = true;
      renderBody();
      searchEl.focus();
    }
    if (btn.dataset.act === 'clients') {
      st.showClients = !st.showClients;
      renderBody();
      bodyEl.querySelector('[data-summary] [data-act=clients]').focus({preventScroll:true});
    }
    if (btn.dataset.toggle != null) {
      const k = btn.dataset.toggle;
      const top = btn.closest('.table-wrap').scrollTop;
      expanded.has(k) ? expanded.delete(k) : expanded.add(k);
      renderBody();
      bodyEl.querySelector('.table-wrap').scrollTop = top;
      [...bodyEl.querySelectorAll('[data-toggle]')].find(item => item.dataset.toggle === k)?.focus({preventScroll:true});
    }
  }, { signal });

  await load(day);
}
