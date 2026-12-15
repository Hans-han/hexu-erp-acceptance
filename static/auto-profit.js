export function mountAuto(host, ui, accounts, day) {
  const { esc, money, api, signal, demo, params } = ui;
  const fmt = v => (v == null ? '待核' : money(v));
  const bps = v => (v == null ? '待核' : `${Number((v / 100).toFixed(4))}%`);
  const pct = v => (v == null ? '—' : `${Number(v.toFixed(4))}%`);
  const opt = (v, t) => `<option value="${esc(v)}">${esc(t)}</option>`;

  if (!accounts.length) {
    host.innerHTML = `<div class="ap-wrap"><p class="ap-notice">暂无可用广告账户，暂无法自动核算，请先接入账户或切换「手动试算」。</p></div>`;
    return;
  }

  const clients = [...new Set(accounts.map(a => a.client))];
  const pref = accounts.find(a => a.product === '巨量千川')?.client;
  const saved = ui.tabState.autoScope;
  const requested = saved?.client || params?.get('client');
  const initClient = requested || pref || clients[0];

  host.innerHTML = `<div class="ap-wrap">
    <div class="ap-bar">
      <div class="ap-filters">
        <label>客户<select name="client">${clients.includes(initClient) ? '' : '<option disabled value="">请重新选择客户</option>'}${clients.map(c => opt(c, c)).join('')}</select></label>
        <label>投放产品<select name="product"></select></label>
        <label>账户<select name="account_id"></select></label>
      </div>
      <div class="ap-actions">
        <button type="button" class="ap-btn" data-reload>重新读取</button>
      </div>
    </div>
    <details class="ap-period">
      <summary>调整周期 <span class="ap-tag" data-window></span></summary>
      <div class="ap-dates">
        <label>参照开始<input type="date" name="ref_start"></label>
        <label>参照结束<input type="date" name="ref_end"></label>
        <label>激励开始<input type="date" name="start" min="2026-01-01" max="2026-12-31"></label>
        <label>激励结束<input type="date" name="end" min="2026-01-01" max="2026-12-31"></label>
        <button type="button" class="ap-btn-ghost" data-reset>恢复默认</button>
      </div>
    </details>
    <div data-body aria-live="polite"></div>
  </div>`;

  const q = s => host.querySelector(s);
  const [selClient, selProd, selAcc] = ['client', 'product', 'account_id'].map(n => q(`[name="${n}"]`));
  const dateEls = ['ref_start', 'ref_end', 'start', 'end'].map(n => q(`[name="${n}"]`));
  const [bodyEl, modeEl, reloadBtn, resetBtn] = [q('[data-body]'), q('[data-window]'), q('[data-reload]'), q('[data-reset]')];
  let rev = 0, customDates = false;

  const clientAccounts = () => accounts.filter(a => a.client === selClient.value);
  function fillProducts(keep) {
    const prods = [...new Set(clientAccounts().map(a => a.product))];
    selProd.innerHTML = prods.map(p => opt(p, p)).join('');
    selProd.value = prods.includes(keep) ? keep : (prods.includes('巨量千川') ? '巨量千川' : (prods[0] ?? ''));
  }
  function fillAccounts(keep) {
    const list = clientAccounts().filter(a => !selProd.value || a.product === selProd.value);
    selAcc.innerHTML = opt('', `全部账户 (${list.length})`) + list.map(a => opt(a.account_id, `${a.account_id} · ${a.product}`)).join('');
    selAcc.value = keep && list.some(a => a.account_id === keep) ? keep : '';
  }

  function render(row) {
    const { period: p, reference: r, inputs: i } = row;
    const isDemo = Boolean(row.demo ?? demo);
    const issues = [...(row.issues || [])];
    if (!row.complete && !issues.length) issues.push('消耗记录不全，请先核对缺报日期。');
    const pending = Boolean(row.policy_pending && row.scenarios?.length);
    const noProfit = !pending && (row.profit == null || !row.complete);

    const heroProfit = pending ? '政策待确认' : (noProfit ? '待核' : money(row.profit));
    const heroLoss = !pending && !noProfit && row.profit < 0 ? ' ap-loss' : '';
    const heroSub = row.policy_pending ? '参照期消耗为零，政策待确认。两种七折方案均不入账。' :
      (noProfit ? '仅显示有依据的分项，待核项目不按零计算。' :
        '素材返点 ＋ 增速返点 ＋ 增量返点 − 对客返点');
    modeEl.textContent = (customDates ? '自定义周期' : '最近 '+p.days+' 天与前 '+r.days+' 天')+
      ' · '+(isDemo&&!customDates&&i.end<day?'最近有账日 ':'截至 ')+i.end;

    const baseCard = (name, range, s, e) => `<div class="ap-base">
      <div class="ap-base-hd"><strong>${name} · ${range.days}天</strong><span>${esc(s)} 至 ${esc(e)}</span></div>
      <div class="ap-base-val"><span>${range.missing ? '已报消耗' : '消耗'} ${fmt(range.missing === range.days * range.accounts ? null : range.spend)}</span><span>日均 ${fmt(range.average)}</span></div>
      ${range.missing ? `<small class="ap-warn">缺 ${range.missing} 个账户日消耗</small>` : ''}
    </div>`;

    const line = (title, formula, val, sub = '') => `<div class="ap-line">
      <div><strong>${title}</strong><small>${esc(formula)}${sub ? ` · ${esc(sub)}` : ''}</small></div>
      <b>${val}</b>
    </div>`;

    const scenHtml = pending ? `<div class="ap-scenarios">${row.scenarios.map((s, idx) => `<div class="ap-scen">
      <strong>${idx === 0 ? '口径一 · 增速不计' : '口径二 · 增速按 1%'}</strong>
      <span>增速(折前) ${fmt(s.growth)} · 折前合计 ${fmt(s.subtotal)}</span>
      <span>七折后 ${fmt(s.total)} · 试算利润 <b>${fmt(s.profit)}</b></span>
    </div>`).join('')}</div>` : '';

    bodyEl.innerHTML = `${isDemo ? '<p class="ap-demo">演示数据 · 素材占比和对客费率为模拟参数，仅供试算。</p>' : ''}
      ${issues.length ? `<div class="ap-notice">${issues.map(t => `<p>${esc(t)}</p>`).join('')}</div>` : ''}
      <div class="ap-hero${heroLoss}${noProfit || pending ? ' ap-pending' : ''}">
        <div class="ap-hero-main"><small>试算利润</small><strong>${heroProfit}</strong><span>${heroSub}</span></div>
        <div class="ap-hero-side">
          <div><small>平台合计</small><b>${pending ? '待确认' : fmt(row.total)}</b></div>
          <div><small>对客扣减</small><b>${fmt(row.customer)}</b></div>
        </div>
      </div>
      ${scenHtml}
      <div class="ap-bases">${baseCard('参照期', r, i.ref_start, i.ref_end)}${baseCard('激励期', p, i.start, i.end)}</div>
      <div class="ap-lines">
        ${line('素材返点', `优质 ${bps(i.quality_bps)} × 2.5% + 首发 ${bps(i.first_bps)} × 2.5%`, fmt(row.material), row.material_source)}
        ${line('增速返点', row.policy_pending ? '参照期为零，增速无计算基数' : `日均增速 ${pct(row.growth_pct)} ÷ 15% × 1% · 实际奖励率 ${pct(row.growth_rate_pct)}（0% 至 1%）`, fmt(row.growth))}
        ${line('增量返点', `（激励期日均 − 参照期日均）× ${p.days}天 × 1.5%（负增量按零计）`, fmt(row.increment))}
        ${line('对客扣减', `激励期总消耗 × ${bps(i.customer_bps)}`, row.customer == null ? '待核' : `− ${money(row.customer)}`, row.customer_source)}
      </div>
      <details class="ap-details">
        <summary>查看数据来源与计算规则</summary>
        <ul>
          <li>素材来源：${esc(row.material_source || '—')}（优质 ${bps(i.quality_bps)} / 首发 ${bps(i.first_bps)}）</li>
          <li>对客来源：${esc(row.customer_source || '—')}（比例 ${bps(i.customer_bps)}）</li>
          <li>2026 年算法按两期实际日均消耗比较，增速达到 15% 时拿满 1%，负增长不计奖。每项四舍五入到分。</li>
          <li>默认周期用于比较近期表现，请按活动约定调整日期。自动核算仅供试算，不保存或入账。</li>
        </ul>
      </details>`;
  }

  async function load() {
    const id = ++rev;
    reloadBtn.disabled = false;
    delete ui.tabState.autoResult;
    bodyEl.innerHTML = '<p class="ap-loading">正在按所选范围核算…</p>';
    modeEl.textContent = customDates ? '自定义周期' : '最近 7 天与前 7 天';
    if (!selClient.value || !selProd.value) {
      bodyEl.innerHTML = '<p class="ap-notice">未找到所选客户的投放账户，请重新选择。</p>';
      return;
    }
    const body = { algorithm: 'auto_2026', as_of: day, client: selClient.value, product: selProd.value, account_id: selAcc.value };
    ui.tabState.autoScope = body;
    if (customDates) {
      const [rs, re, s, e] = dateEls.map(el => el.value);
      if (!rs || !re || !s || !e || rs > re || re >= s || s > e || s < '2026-01-01' || e > '2026-12-31') {
        bodyEl.innerHTML = '<p class="ap-notice">请填写完整的起止日期。参照期须早于激励期，激励期须在 2026 年内。</p>';
        return;
      }
      Object.assign(body, { ref_start: rs, ref_end: re, start: s, end: e });
    }
    reloadBtn.disabled = true;
    try {
      const row = await api('/api/ads/profit-preview', { method: 'POST', body, signal });
      if (id !== rev || signal.aborted) return;
      if (row.inputs) dateEls.forEach(el => { el.value = row.inputs[el.name] || ''; });
      ui.tabState.autoResult = row.inputs;
      render(row);
    } catch (err) {
      if (id === rev && !signal.aborted) bodyEl.innerHTML = `<p class="ap-notice">${esc(err.message || '核算请求失败')}</p>`;
    } finally {
      if (id === rev) reloadBtn.disabled = false;
    }
  }

  selClient.value = initClient;
  fillProducts(saved?.product);
  const requestedAccount = saved?.account_id ?? params?.get('account');
  fillAccounts(requestedAccount);
  if(requestedAccount && selAcc.value !== requestedAccount){
    bodyEl.innerHTML='<p class="ap-notice">账户不在当前客户名下，请核对归属后重新选择。</p>';
    selAcc.value='';
  }
  if (saved?.start) {
    customDates = true;
    dateEls.forEach(el => { el.value = saved[el.name]; });
  }

  selClient.onchange = () => { fillProducts(); fillAccounts(); load(); };
  selProd.onchange = () => { fillAccounts(); load(); };
  selAcc.onchange = () => load();
  dateEls.forEach(el => {
    el.onchange = () => { customDates = true; load(); };
  });
  resetBtn.onclick = () => { customDates = false; dateEls.forEach(el => { el.value = ''; }); load(); };
  reloadBtn.onclick = () => load();

  if(!requestedAccount || selAcc.value === requestedAccount) load();
}
