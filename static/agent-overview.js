import { matches } from './reconcile-search.js';

const clip = (s, n = 26) => {
  const t = String(s ?? '');
  return t.length > n ? t.slice(0, n) + '…' : t;
};

export async function renderAgent(ui, page = 'dashboard') {
  const { root, api, esc, money, signal, params, tabState } = ui;
  const st = tabState || {};
  const title = {dashboard:'千川经营总览', agency:'客户消耗明细', ads:'广告账户消耗', statements:'客户月内消耗核对', mobile:'千川日耗速览',board:'千川消耗看板'}[page];
  const isAccountView = page === 'ads' || page === 'mobile';
  const pDay = params?.get ? params.get('day') : params?.day;
  let day = st.day ?? pDay ?? params?.get('date') ?? '';
  let q = st.q ?? '';
  const expanded = st.expanded instanceof Set ? st.expanded : (st.expanded = new Set());
  let data = null, seq = 0, ac = null;
  signal?.addEventListener('abort', () => ac?.abort(), {once:true});

  const fmt = v => (v == null ? '—' : esc(money(v)));
  const sum = (list, k) => list.reduce((a, r) => a + (Number(r[k]) || 0), 0);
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
    <div class="rc-filters"><label>搜索客户 / 投放名称 / ID<input type="search" data-act="q" autocomplete="off" value="${esc(q)}" placeholder="客户名、投放名称或完整/片段ID"></label></div>
    <div data-body><p class="rc-hint">加载中…</p></div>
  </section>`;

  const dayEl = root.querySelector('[data-act="day"]');
  const latestEl = root.querySelector('[data-act="latest"]');
  const linkEl = root.querySelector('[data-act="reconcile"]');
  const bodyEl = root.querySelector('[data-body]');

  const renderBody = () => {
    if (!data) return;
    const curDay = data.day || day || '';
    const allRows = Array.isArray(data.rows) ? data.rows : [];
    const rows = (q ? allRows.filter(r => matches(r, q)) : allRows).slice().sort((a, b) => (Number(b.cost_cents) || 0) - (Number(a.cost_cents) || 0));
    const has = rows.length > 0;
    const active = rows.filter(r => (Number(r.cost_cents) || 0) > 0 || (Number(r.bid_cents) || 0) > 0).length;
    const coSet = new Set(rows.map(r => r.company_id || r.customer || '未归属'));
    const cards = `<div data-summary>
      <div>当日全域消耗<strong>${has ? fmt(sum(rows, 'cost_cents')) : '—'}</strong></div>
      <div>当日竞价消耗<strong>${has ? fmt(sum(rows, 'bid_cents')) : '—'}</strong></div>
      <div>当日有消耗户数 / 总数<strong>${has ? `${active} / ${rows.length}` : '—'}</strong></div>
      <div>客户数<strong>${has ? coSet.size : '—'}</strong></div>
    </div>`;

    let content = `<p class="rc-hint">${allRows.length ? '无匹配记录' : '当天没有已同步记录，请选择其他日期。'}</p>`;
    if (has && isAccountView) {
      content = `<table><thead><tr><th>投放账户</th><th>客户</th><th class="num">当日全域</th><th class="num">当日竞价</th><th class="num">月内已报全域</th></tr></thead><tbody>${rows.map(r => `<tr>
        <td data-label="投放账户"><a href="${esc(rcHref(r.day || curDay, r.advertiser_id))}" title="${esc(r.advertiser_name)}">${esc(clip(r.advertiser_name || r.advertiser_id))}</a><small>${esc(r.advertiser_id)}</small></td>
        <td data-label="客户"><span title="${esc(r.customer)}">${esc(clip(r.customer || '—', 20))}</span>${r.mismatch ? '<small class="rc-gap">归属待核</small>' : ''}</td>
        <td class="num" data-label="当日全域">${fmt(r.cost_cents)}</td>
        <td class="num" data-label="当日竞价">${fmt(r.bid_cents)}</td>
        <td class="num" data-label="月内已报全域">${fmt(r.month_cost_cents)}${r.reported_days != null ? `<small>已报 ${esc(r.reported_days)} 天</small>` : ''}</td>
      </tr>`).join('')}</tbody></table>`;
    } else if (has) {
      const map = new Map();
      for (const r of rows) {
        const key = r.company_id || r.customer || '未归属';
        let g = map.get(key);
        if (!g) map.set(key, g = { key, company_id: r.company_id || '', customer: r.customer || '未归属客户', items: [], cost: 0, bid: 0, month: 0, mismatch: false });
        g.items.push(r);
        g.cost += Number(r.cost_cents) || 0;
        g.bid += Number(r.bid_cents) || 0;
        g.month += Number(r.month_cost_cents) || 0;
        if (r.mismatch) g.mismatch = true;
      }
      const groups = [...map.values()].sort((a, b) => b.cost - a.cost);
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
          <td data-label="客户名"><b title="${esc(g.customer)}">${esc(clip(g.customer, 22))}</b>${g.company_id ? `<small>${esc(g.company_id)}${g.mismatch ? ' · <span class="rc-gap">归属待核</span>' : ''}</small>` : ''}</td>
          <td class="num" data-label="账户数">${g.items.length}</td>
          <td class="num" data-label="当日全域">${fmt(g.cost)}</td>
          <td class="num" data-label="当日竞价">${fmt(g.bid)}</td>
          <td class="num" data-label="月内已报全域">${fmt(g.month)}</td>
          <td data-label="明细"><div class="rc-actions"><button type="button" data-toggle="${esc(g.key)}">${open ? '收起' : '查明细'}</button></div></td>
        </tr>${sub}`;
      }).join('')}</tbody></table>`;
    }
    bodyEl.innerHTML = `${cards}<div class="table-wrap">${content}</div>`;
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
    if (e.target.dataset.act === 'q') { q = st.q = e.target.value; renderBody(); }
  }, { signal });
  root.addEventListener('change', e => {
    if (e.target.dataset.act === 'day') load(e.target.value);
  }, { signal });
  root.addEventListener('click', e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    if (btn.dataset.act === 'latest') load('');
    if (btn.dataset.toggle != null) {
      const k = btn.dataset.toggle;
      expanded.has(k) ? expanded.delete(k) : expanded.add(k);
      renderBody();
    }
  }, { signal });

  await load(day);
}
