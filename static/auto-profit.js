import {mountContracts} from './rebate-contracts.js';
export function mountAuto(host, ui, accounts, day) {
  const { esc, money, api, signal, demo, params } = ui;
  const bps = v => (v == null ? '未提供' : `${Number((v / 100).toFixed(4))}%`);
  const pct = v => (v == null ? '—' : `${Number(v.toFixed(6))}%`);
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
    <form class="ap-trial" data-rebate-options hidden>
      <label>核算口径<select name="basis">
        <option value="growth_increment">增速 ＋ 增量</option>
        <option value="legacy">历史三项复核（含素材）</option>
      </select></label>
      <label data-deduction>对客扣点（%，选填）<input name="trial_pct" inputmode="decimal" maxlength="6" placeholder="如 1.5"></label>
      <button class="ap-btn" type="submit">试算</button>
      <button class="ap-btn-ghost" type="button" data-clear-rate>清除扣点</button>
    </form>
    <div data-contracts></div>
    <div data-body aria-live="polite"></div>
  </div>`;

  const q = s => host.querySelector(s);
  const [selClient, selProd, selAcc] = ['client', 'product', 'account_id'].map(n => q(`[name="${n}"]`));
  const dateEls = ['ref_start', 'ref_end', 'start', 'end'].map(n => q(`[name="${n}"]`));
  const [bodyEl, modeEl, reloadBtn, resetBtn] = [q('[data-body]'), q('[data-window]'), q('[data-reload]'), q('[data-reset]')];
  let rev = 0, customDates = false;
  const options=q('[data-rebate-options]'), basis=options.elements.basis, rate=options.elements.trial_pct;
  options.hidden=!ui.agentFeed;
  if(saved?.rebate_basis==='growth_increment' && Number.isInteger(saved.supplement_customer_bps))
    rate.value=String(saved.supplement_customer_bps/100);
  const growthOnly=()=>ui.agentFeed && basis.value==='growth_increment';
  const syncBasis=()=>{
    ui.tabState.rebateBasis=basis.value;
    for(const el of options.querySelectorAll('[data-deduction],button'))el.hidden=!growthOnly();
  };
  if(ui.tabState.rebateBasis==='legacy')basis.value='legacy';
  syncBasis();
  const resetRate=()=>{ rate.value=''; };
  options.onsubmit=e=>{e.preventDefault();load();};
  q('[data-clear-rate]').onclick=()=>{ resetRate(); load(); };
  basis.onchange=()=>{
    resetRate();
    syncBasis();
    load();
  };
  rate.oninput=()=>{
    rev++; reloadBtn.disabled=false;
    delete ui.tabState.autoResult;
    bodyEl.innerHTML='<p class="ap-notice">扣点已修改，按回车或点「试算」更新结果。</p>';
  };

  const clientAccounts = () => accounts.filter(a => a.client === selClient.value);
  function fillProducts(keep) {
    const prods = [...new Set(clientAccounts().map(a => a.product))];
    selProd.innerHTML = prods.map(p => opt(p, p)).join('');
    selProd.value = prods.includes(keep) ? keep : (prods.includes('巨量千川') ? '巨量千川' : (prods[0] ?? ''));
  }
  function fillAccounts(keep) {
    const options = new Map();
    for (const a of clientAccounts()) {
      if (selProd.value && a.product !== selProd.value) continue;
      if (!options.has(a.account_id) || a.is_current) options.set(a.account_id, a);
    }
    const list = [...options.values()];
    selAcc.innerHTML = opt('', ui.agentFeed?'全部账户（按核算期归属）':'全部账户 ('+list.length+')') +
      list.map(a => opt(a.account_id, a.account_id+' · '+a.product+(a.is_current===false?' · 历史归属至 '+a.latest_day:''))).join('');
    selAcc.value = keep && list.some(a => a.account_id === keep) ? keep : '';
  }

  function render(row) {
    const { period: p, reference: r, inputs: i } = row;
    const two = row.rebate_basis==='growth_increment';
    const isDemo = Boolean(row.demo ?? demo);
    const hasUnresolved = (row.unresolved || 0) > 0;
    const pending = Boolean(row.policy_pending);
    const completeProfit = Boolean(row.complete && !hasUnresolved && !pending && row.profit != null);
    const issues = [...(row.issues || [])];
    if (!row.complete && !issues.length) issues.push('消耗记录不全，请先核对缺报日期。');


    modeEl.textContent = (customDates ? '自定义周期' : `最近 ${p.days} 天与前 ${r.days} 天`) +
      ' · ' + (isDemo && !customDates && i.end < day ? '最近有账日 ' : '截至 ') + i.end + (row.source==='qianchuan_agent' && row.scope_ids ? ' · 本次 '+row.scope_ids.length+' 户' : '');

    const masked = !row.complete || hasUnresolved;
    const materialMissing = row.material == null && (i.quality_bps == null || i.first_bps == null);
    const need = [materialMissing && '优质和首发素材的消耗占比', i.customer_bps == null && i.customer_amount == null && '客户合同返点比例或金额'].filter(Boolean);
    let heroLabel, heroVal, heroSub;
    if (masked) {
      heroLabel = '试算范围不完整';
      heroVal = !row.complete ? '消耗缺报' : '消耗有差异';
      heroSub = r.missing&&!p.missing ? '参照期缺报，仅展示有依据的激励期分项。补齐后再核算增速、增量和利润。' : !row.complete ? '请先补齐下方缺报的账户日，再计算返点。' : '请先核对消耗差异，再计算合计和利润。';
    } else if (pending) {
      heroLabel = '参照期消耗为零';
      heroVal = '两种口径并列试算';
      heroSub = two?'增速与增量合计后打七折，对客返点不打折。两种结果均不入账。':'平台三项奖励合计后打七折，客户返点不打折。两种结果均不入账。';
    } else if (two) {
      heroLabel='平台返点合计';
      heroVal=money(row.total);
      heroSub='增速返点 '+money(row.growth)+' ＋ 增量返点 '+money(row.increment)+'。素材不再单独计奖。';
    } else if (completeProfit) {
      heroLabel = '试算利润';
      heroVal = money(row.profit);
      heroSub = '平台返点合计 − 返给客户的金额';
    } else {
      heroLabel = materialMissing ? '已算出的平台返点小计' : '平台返点合计';
      heroVal = money(row.known_platform_cents);
      heroSub = `增速 ${money(row.growth)} ＋ 增量 ${money(row.increment)}` +
        (materialMissing ? '，未含素材返点' : ' ＋ 素材 '+money(row.material));
    }
    const sideInfo = two
      ? '<div><small>扣点后试算利润</small><b>'+(completeProfit?money(row.profit):pending?'见两种口径':masked?'需核对消耗':'可填扣点')+'</b></div>'
      : completeProfit
      ? '<div><small>平台返点合计</small><b>'+money(row.total)+'</b></div>'
      : '<div><small>试算利润</small><b>'+(masked?'需先核对消耗':pending?'见两种口径':materialMissing&&row.customer==null?'缺素材和合同':materialMissing?'缺素材数据':'缺客户合同')+'</b></div>';
    const sideCustomerVal = row.customer != null ? money(row.customer) : !row.complete ? '消耗缺报' : two ? '未扣减' : '需合同返点金额或比例';
    const scenarios = row.scenarios || row.known_scenarios || [];
    const scenHtml = pending&&!masked ? `<div class="ap-scenarios">${scenarios.map((s, idx) => `<div class="ap-scen">
      <strong>${idx === 0 ? '口径一 · 不计增速' : '口径二 · 增速按 1%'}</strong>
      <span>折前增速返点 ${money(s.growth)} · 折前增量返点 ${money(row.increment)}</span>
      <span>${s.known_platform_cents != null ? '七折后小计（未含素材） '+money(s.known_platform_cents) : '七折后平台返点 '+money(s.total)}</span>
      ${s.profit != null?'<b>试算利润 '+money(s.profit)+'</b>':''}
    </div>`).join('')}</div>` : '';

    const growthFormula = pending ? '参照期日均为零，无法计算增速。按两种口径试算。' :
      !row.complete ? '需补齐两期消耗后计算日均增速' :
      `激励期消耗 ${money(p.spend)} × 奖励率。日均增速 ${pct(row.growth_pct)} ÷ 15% × 1%，奖励率约 ${pct(row.growth_rate_pct)}（最低 0%，最高 1%）。`;
    const materialFormula = row.material_summary
      ? `优质消耗 ${money(row.material_summary.quality_cents)} × 2.5% ＋ 首发消耗 ${money(row.material_summary.first_cents)} × 2.5%。依据已核验的素材明细。`
      : materialMissing
      ? '优质素材消耗 × 2.5% ＋ 首发素材消耗 × 2.5%。'+(ui.agentFeed ? (row.material_source || '请提供正式返点明细。') : '需补两类消耗占比或导入标签明细。')
      : i.quality_bps==null||i.first_bps==null ? '优质与首发素材消耗分别按 2.5% 计奖。'
      : `激励期消耗 ×（优质占比 ${bps(i.quality_bps)} ＋ 首发占比 ${bps(i.first_bps)}）× 2.5%`;
    const customerFormula = i.customer_amount!=null ? '按客户合同约定的固定金额返还' :
      i.customer_bps!=null ? '激励期消耗 × 合同返点比例 '+bps(i.customer_bps)+(ui.agentFeed?' · '+row.customer_source:'') :
      (ui.agentFeed ? (row.customer_source || '缺少客户合同')+'。请由管理员或财务维护合同，或手动填写金额试算。' : '按激励期消耗 × 合同返点比例，或按约定固定金额返还给客户。利润中要减去这笔钱。');
    const items = [
      ['增速返点', growthFormula, row.growth, pending?'见两种口径':'消耗缺报'],
      [pending?'增量返点（折前）':'增量返点', `（激励期日均消耗 − 参照期日均消耗）× ${p.days} 天 × 1.5%，负增量按 0 计。`, row.increment, '消耗缺报'],
      [pending||r.missing?'素材返点（折前）':'素材返点', materialFormula, row.material, materialMissing?'缺素材消耗':'消耗缺报'],
      ['返给客户的金额', customerFormula, row.customer, !row.complete?'消耗缺报':'缺合同返点']
    ];
    if(two) items.splice(2,2);
    const baseCard = (name, range, s, e) => {
      const allMissing = range.missing && range.missing === range.days * range.accounts;
      const spendText = range.spend != null && !allMissing ? money(range.spend) : '暂无';
      const avgText = range.average != null ? money(range.average) : '暂缺';
      return `<div class="ap-base">
        <div class="ap-base-hd"><strong>${name} · ${range.days}天</strong><span>${esc(s)} 至 ${esc(e)}</span></div>
        <div class="ap-base-val"><span>${range.missing ? '已报消耗' : '消耗'} ${spendText}</span><span>日均 ${avgText}</span></div>
        ${range.missing ? `<small class="ap-warn">缺 ${range.missing} 个账户日消耗</small>` : ''}
      </div>`;
    };

    bodyEl.innerHTML = `${isDemo ? '<p class="ap-demo">演示数据 · 含模拟参数，仅供试算。</p>' : ''}
      <div class="ap-hero${completeProfit&&row.profit<0?' ap-loss':masked||pending?' ap-pending':''}">
        <div class="ap-hero-main"><small>${heroLabel}</small><strong>${heroVal}</strong><span>${esc(heroSub)}</span></div>
        <div class="ap-hero-side">
          <div><small>返给客户</small><b>${sideCustomerVal}</b></div>
          ${sideInfo}
        </div>
      </div>
      ${row.scope_notice?'<p class="ap-notice">'+esc(row.scope_notice)+'</p>':''}
      ${scenHtml}
      ${(masked||two&&issues.length)?'<div class="ap-notice">'+issues.map(t=>'<p>'+esc(t)+'</p>').join('')+'</div>':''}
      ${two?'<p class="ap-notice">'+esc(row.customer!=null?row.customer_source+' · 实际采用 '+bps(i.customer_bps)+' × 激励期消耗。':'未扣减对客返点，合计为平台奖励。填入扣点后可试算利润，不修改合同。')+'</p>':''}
      ${!two&&!masked&&need.length?`<div class="ap-supplement"><span>还需补充${esc(need.join('、'))}。将沿用所选账户和日期。</span><button type="button" class="ap-btn" data-fill-profit>补充资料试算</button></div>`:''}
      <div class="ap-lines">
        ${items.map(([title,formula,amount,missing]) => `<div class="ap-line">
          <div><strong>${title}</strong><small>${esc(formula)}</small></div>
          <b${amount==null?' class="ap-missing"':''}>${amount==null?missing:money(amount)}</b>
        </div>`).join('')}
      </div>
      <div class="ap-bases">${baseCard('参照期', r, i.ref_start, i.ref_end)}${baseCard('激励期', p, i.start, i.end)}</div>
      <details class="ap-details">
        <summary>查看数据来源与口径说明</summary>
        <ul>
          <li ${two?'hidden':''}>素材依据为${esc(row.material_source || '未提供')}（优质 ${bps(i.quality_bps)} / 首发 ${bps(i.first_bps)}）</li>
          <li>客户返点依据为${esc(row.customer_source || '未提供')}（比例 ${bps(i.customer_bps)}）</li>
          <li>日均增速等于激励期日均消耗除以参照期日均消耗再减 1。按未取整的日均和比率计算，各项四舍五入到分。缺数据不补零。</li>
        </ul>
      </details>`;
  }

  const contracts = q('[data-contracts]');
  function contractPanel(scope) {
    if (!ui.manageContracts || scope.product!=='巨量千川') return;
    mountContracts(contracts, ui, accounts, scope, async () => {
      await load();
      if(contracts.isConnected && selClient.value===scope.client){
        const box = contracts.querySelector('details');
        if(box) box.open=true;
      }
    });
  }

  async function load() {
    contracts.replaceChildren();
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
    if(growthOnly()){
      body.rebate_basis='growth_increment';
      const v=rate.value.trim();
      if(v){
        if(!/^[0-9]{1,3}(?:[.][0-9]{1,2})?$/.test(v) || Number(v)>100){
          bodyEl.innerHTML='<p class="ap-notice" role="alert">对客扣点须在 0% 至 100% 之间，最多两位小数。</p>';
          return;
        }
        body.supplement_customer_bps=Math.round(Number(v)*100);
      }
    }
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
      ui.tabState.autoResult = row.inputs ? {
        ...row.inputs,
        official_material: Boolean(row.material_summary && row.material != null && !row.demo),
        material_source: row.material_source || '',
      } : null;
      if(growthOnly() && body.supplement_customer_bps!=null && row.inputs?.customer_bps!=null){
        rate.value=String(row.inputs.customer_bps/100);
        if(row.inputs.customer_bps!==body.supplement_customer_bps) delete ui.tabState.autoScope.supplement_customer_bps;
      }
      render(row);
      contractPanel({...body, ...row.inputs});
    } catch (err) {
      if (id === rev && !signal.aborted) contractPanel(body);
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

  selClient.onchange = () => { resetRate(); fillProducts(); fillAccounts(); load(); };
  selProd.onchange = () => { resetRate(); fillAccounts(); load(); };
  selAcc.onchange = () => { resetRate(); load(); };
  dateEls.forEach(el => {
    el.onchange = () => { customDates = true; load(); };
  });
  resetBtn.onclick = () => { customDates = false; dateEls.forEach(el => { el.value = ''; }); load(); };
  reloadBtn.onclick = () => load();

  if(!requestedAccount || selAcc.value === requestedAccount) load();
}
