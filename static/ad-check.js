const STATUS_LABELS = {
  matched: '匹配',
  diff: '差额',
  missing_platform: '缺平台',
  missing_erp: '缺ERP',
  missing_both: '双方缺报',
};

const READINESS_FIELDS = [
  ['enterprise_verified', '1. 企业主体认证'],
  ['app_approved', '2. 应用审核通过'],
  ['read_scope', '3. 只读权限已开启'],
  ['account_authorized', '4. 广告账户已授权'],
  ['token_valid', '5. 访问凭证有效'],
  ['report_reconciled', '6. 真实报表已核对'],
];

const READINESS_STEP_LABELS = Object.fromEntries(READINESS_FIELDS);

const READINESS_STATUS_LABELS = {
  ready: '可核对（仅反映人工自填）',
  blocked: '存在阻断项',
  unknown: '存在未知前置条件',
};

function signedMoney(cents, money) {
  if (cents == null) return '—';
  if (cents > 0) return '+' + money(cents);
  if (cents < 0) return '-' + money(Math.abs(cents));
  return money(0);
}

function diffClass(cents) {
  if (cents == null) return '';
  if (cents > 0) return 'ac-diff-pos';
  if (cents < 0) return 'ac-diff-neg';
  return 'ac-diff-zero';
}

function csvCell(value, { textId = false, numeric = false } = {}) {
  const s = String(value ?? '').replace(/[\r\n\t]+/g, ' ');
  if (numeric) {
    return s === '' ? '""' : s;
  }
  let out = s;
  if (textId && out !== '' && !out.startsWith("'")) {
    out = "'" + out;
  } else if (/^\s*[=+\-@]/.test(out)) {
    out = "'" + out;
  }
  return '"' + out.replace(/"/g, '""') + '"';
}

function centsToYuan(cents) {
  if (cents == null) return '';
  const sign = cents < 0 ? '-' : '';
  const abs = Math.abs(cents);
  return sign + Math.floor(abs / 100) + '.' + String(abs % 100).padStart(2, '0');
}

function downloadCsv(filename, text) {
  const blob = new Blob(['\uFEFF' + text], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function renderAdCheck(ui) {
  const { api, esc: e, money, root, signal, toast, demo } = ui;
  let metaInfo = null;
  let currentResult = null;
  let csvText = '';
  let csvFileName = '';
  let fileSeq = 0;
  let requestSeq = 0;
  let readinessSeq = 0;
  let busy = false;

  const q = sel => root.querySelector(sel);

  function renderPageShell() {
    const clients = metaInfo?.clients || [];
    const defaultDate = metaInfo?.default_date || ui.today || '';
    const clientOptions = clients.length
      ? clients.map(c => `<option value="${e(c)}">${e(c)}</option>`).join('')
      : '<option value="">暂无千川客户</option>';

    root.innerHTML = `<div class="ac-page">
      <section class="panel">
        <div class="ac-head">
          <div>
            <h2>平台文件核对</h2>
            <p class="ac-sub">${demo
              ? '演示模式：直接基于模拟账本生成含差异的平台对比样例，供复核演示。'
              : '按日期和账户核对平台 CSV 与 ERP 已登记消耗。仅留操作记录，不保存文件，不改账。'}</p>
          </div>
          <span class="badge ${demo ? 'warn' : 'good'}">${demo ? '演示模式 · 模拟样例' : '正式模式 · 只读核对'}</span>
        </div>

        <div class="ac-controls">
          <label>客户名称
            <select data-client>${clientOptions}</select>
          </label>
          <label>开始日期
            <input type="date" data-start value="${e(defaultDate)}" max="${e(metaInfo?.today || ui.today || '')}">
          </label>
          <label>结束日期
            <input type="date" data-end value="${e(defaultDate)}" max="${e(metaInfo?.today || ui.today || '')}">
          </label>
          ${demo
            ? `<button type="button" class="btn primary" data-run-sample>生成模拟核对样例</button>`
            : `<label class="ac-file-label">本地 CSV 文件（UTF-8）
                 <input type="file" data-file accept=".csv,text/csv">
                 <span class="ac-file-name" data-file-name>未选择文件</span>
               </label>
               <button type="button" class="btn" data-template>下载模板 CSV</button>
               <button type="button" class="btn primary" data-run-check>只读核对</button>`}
        </div>
        <div data-form-error class="form-error" role="alert"></div>
      </section>

      <section class="panel" data-result-panel hidden>
        <div class="ac-head">
          <div>
            <h3>核对汇总与明细</h3>
            <p class="ac-sub" data-result-scope></p>
          </div>
          <div class="ac-actions">
            <button type="button" class="btn" data-export-anomaly>导出异常明细 CSV</button>
          </div>
        </div>
        <div data-warnings></div>
        <div data-overall-banner></div>
        <div class="ac-summary" data-summary></div>
        <div class="ac-filter-bar">
          <div class="ac-filter-group">
            <label>状态筛选
              <select data-filter-status>
                <option value="all">全部明细</option>
                <option value="anomaly">仅异常（含差额/缺报/待复核）</option>
                <option value="diff">差额</option>
                <option value="missing_platform">缺平台</option>
                <option value="missing_erp">缺ERP</option>
                <option value="missing_both">双方缺报</option>
                <option value="pending">千川待复核</option>
                <option value="matched">匹配</option>
              </select>
            </label>
            <label>搜索账户 ID
              <input type="search" data-filter-account placeholder="输入账户 ID 关键字">
            </label>
          </div>
          <small class="ac-sub" data-filter-count></small>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>日期</th>
                <th>账户 ID</th>
                <th class="num">平台消耗</th>
                <th class="num">ERP 账本</th>
                <th class="num">差额（平台−ERP）</th>
                <th>核对状态</th>
                <th>千川待复核</th>
              </tr>
            </thead>
            <tbody data-tbody></tbody>
          </table>
        </div>
        <p class="empty" data-table-empty hidden></p>
      </section>

      <section class="panel">
        <details class="ac-readiness">
          <summary>
            <span>巨量接入前置条件自查（6 项 + 业务码）</span>
            <small class="ac-sub">折叠/展开 · 仅反映人工选择，不访问平台</small>
          </summary>
          <div class="ac-readiness-body">
            <p class="ac-banner warn">提示：以下六项状态及业务码仅反映您手动选择的自查结果，不代表平台实时状态；本工具不会访问平台接口，也不会索取真实密钥或访问凭证。</p>
            <div class="ac-readiness-grid">
              ${READINESS_FIELDS.map(([key, label]) => `<label>${e(label)}
                <select data-ready-field="${e(key)}">
                  <option value="">未知（未核实）</option>
                  <option value="1">已通过</option>
                  <option value="0">未通过</option>
                </select>
              </label>`).join('')}
              <label>平台业务码（可选）
                <input type="text" data-ready-code inputmode="numeric" maxlength="9" placeholder="例如 40104，留空表示无">
              </label>
            </div>
            <div class="ac-actions">
              <button type="button" class="btn primary" data-ready-submit>生成自查建议</button>
              <button type="button" class="btn" data-ready-reset>重置自查选项</button>
            </div>
            <div data-ready-result></div>
          </div>
        </details>
      </section>
    </div>`;
  }

  function clearResult() {
    currentResult = null;
    requestSeq++;
    const panel = q('[data-result-panel]');
    if (panel) panel.hidden = true;
    const err = q('[data-form-error]');
    if (err) err.textContent = '';
  }

  function filteredRows() {
    if (!currentResult) return [];
    const statusFilter = q('[data-filter-status]').value;
    const accountTerm = q('[data-filter-account]').value.trim().toLowerCase();
    return currentResult.rows.filter(r => {
      if (accountTerm && !String(r.account_id).toLowerCase().includes(accountTerm)) return false;
      if (statusFilter === 'all') return true;
      if (statusFilter === 'anomaly') return r.status !== 'matched' || r.pending_review;
      if (statusFilter === 'pending') return r.pending_review === true;
      return r.status === statusFilter;
    });
  }

  function renderResult() {
    const panel = q('[data-result-panel]');
    if (!currentResult) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    const s = currentResult.summary;
    q('[data-result-scope]').textContent =
      `客户：${currentResult.client} · 区间：${currentResult.start} 至 ${currentResult.end}`
      + (currentResult.sample ? ' · 模拟对比样例' : '');

    const warningsEl = q('[data-warnings]');
    warningsEl.innerHTML = (currentResult.warnings || [])
      .map(w => `<p class="ac-banner warn">${e(w)}</p>`)
      .join('');

    const bannerEl = q('[data-overall-banner]');
    if (s.all_matched) {
      bannerEl.innerHTML = `<p class="ac-banner good">全部 ${e(s.total_rows)} 条账户日记录均核对一致，且无千川待复核记录。</p>`;
    } else if (s.comparable_count > 0 && s.net_diff_cents === 0 && s.abs_diff_cents > 0) {
      bannerEl.innerHTML = `<p class="ac-banner warn">注意：可比项净差额为 ¥0.00，但存在正负相抵差额（绝对差额 ${e(money(s.abs_diff_cents))}），共 ${e(s.anomaly_count)} 项异常${s.pending_review_count ? `、${e(s.pending_review_count)} 项千川待复核` : ''}，请逐项核实。</p>`;
    } else {
      bannerEl.innerHTML = `<p class="ac-banner warn">共 ${e(s.total_rows)} 条明细：异常 ${e(s.anomaly_count)} 项（差额 ${e(s.diff_count)}、缺平台 ${e(s.missing_platform_count)}、缺ERP ${e(s.missing_erp_count)}、双方缺报 ${e(s.missing_both_count)}），千川待复核 ${e(s.pending_review_count)} 项。</p>`;
    }

    const pMissing = s.missing_platform_count + s.missing_both_count;
    const pReported = s.total_rows - pMissing;
    const eMissing = s.missing_erp_count + s.missing_both_count;
    const eReported = s.total_rows - eMissing;
    const noComparable = s.comparable_count === 0;
    const cards = [
      ['可比项净差（平台−ERP）', noComparable ? '暂无可比记录' : signedMoney(s.net_diff_cents, money), noComparable ? '无双方均有记录的条目' : `可比 ${s.comparable_count} 条`, true],
      ['可比项绝对差额', s.abs_diff_cents == null ? '—' : money(s.abs_diff_cents), noComparable ? '暂无可比记录' : (s.abs_diff_cents > 0 && s.net_diff_cents === 0 ? '存在正负抵消' : '逐户绝对值合计'), false],
      [pMissing > 0 ? '平台已报消耗合计' : '平台消耗合计', s.platform_total_cents == null ? '—' : money(s.platform_total_cents), s.platform_total_cents == null ? '全部缺报' : (pMissing > 0 ? `已报 ${pReported} 条，缺报 ${pMissing} 条` : `可比口径 ${s.comparable_platform_cents == null ? '—' : money(s.comparable_platform_cents)}`), false],
      [eMissing > 0 ? 'ERP 已报账本合计' : 'ERP 账本合计', s.erp_total_cents == null ? '—' : money(s.erp_total_cents), s.erp_total_cents == null ? '全部缺报' : (eMissing > 0 ? `已报 ${eReported} 条，缺报 ${eMissing} 条` : `可比口径 ${s.comparable_erp_cents == null ? '—' : money(s.comparable_erp_cents)}`), false],
      ['异常 / 待复核', `${s.anomaly_count} / ${s.pending_review_count}`, `匹配 ${s.matched_count} 条`, false],
    ];
    q('[data-summary]').innerHTML = cards
      .map(([label, val, sub, hi]) => `<div class="ac-stat${hi ? ' ac-highlight' : ''}"><span>${e(label)}</span><strong>${e(val)}</strong><small>${e(sub)}</small></div>`)
      .join('');

    renderRows();
  }

  function renderRows() {
    if (!currentResult) return;
    const rows = filteredRows();
    q('[data-filter-count]').textContent = `显示 ${rows.length} / ${currentResult.rows.length} 条`;
    const tbody = q('[data-tbody]');
    const emptyEl = q('[data-table-empty]');
    if (!rows.length) {
      tbody.innerHTML = '';
      emptyEl.hidden = false;
      emptyEl.textContent = currentResult.rows.length ? '当前筛选条件下无匹配记录。' : '所选期间暂无明细记录。';
      return;
    }
    emptyEl.hidden = true;
    tbody.innerHTML = rows.map(r => `<tr>
      <td>${e(r.date)}</td>
      <td><code>${e(r.account_id)}</code></td>
      <td class="num">${r.platform_cents == null ? '<span class="muted">缺报</span>' : e(money(r.platform_cents))}</td>
      <td class="num">${r.erp_cents == null ? '<span class="muted">缺报</span>' : e(money(r.erp_cents))}</td>
      <td class="num ${diffClass(r.diff_cents)}">${r.diff_cents == null ? '—' : e(signedMoney(r.diff_cents, money))}</td>
      <td><span class="ac-badge ${e(r.status)}">${e(STATUS_LABELS[r.status] || r.status)}</span></td>
      <td>${r.pending_review ? '<span class="ac-badge pending">待复核</span>' : '<span class="ac-badge clear">无</span>'}</td>
    </tr>`).join('');
  }

  async function loadSample(params = {}) {
    const seq = ++requestSeq;
    const errEl = q('[data-form-error]');
    if (errEl) errEl.textContent = '';
    const qs = new URLSearchParams({ sample: '1' });
    if (params.client) qs.set('client', params.client);
    if (params.start) qs.set('start', params.start);
    if (params.end) qs.set('end', params.end);
    try {
      const res = await api('/api/ad-check?' + qs.toString(), { signal });
      if (signal.aborted || seq !== requestSeq) return;
      currentResult = res;
      if (q('[data-client]') && res.client) q('[data-client]').value = res.client;
      if (q('[data-start]') && res.start) q('[data-start]').value = res.start;
      if (q('[data-end]') && res.end) q('[data-end]').value = res.end;
      renderResult();
    } catch (err) {
      if (signal.aborted || seq !== requestSeq) return;
      if (errEl) errEl.textContent = err.message || '加载模拟样例失败';
    }
  }

  async function runCheck() {
    if (busy) return;
    const errEl = q('[data-form-error]');
    errEl.textContent = '';
    const client = q('[data-client]').value;
    const start = q('[data-start]').value;
    const end = q('[data-end]').value;
    if (!client) { errEl.textContent = '请选择客户名称。'; return; }
    if (!start || !end) { errEl.textContent = '请选择核对起止日期。'; return; }
    if (!csvText) { errEl.textContent = '请先选择本地 UTF-8 CSV 文件。'; return; }

    const seq = ++requestSeq;
    const btn = q('[data-run-check]');
    busy = true;
    btn.disabled = true;
    btn.textContent = '核对中…';
    try {
      const res = await api('/api/ad-check', {
        method: 'POST',
        signal,
        body: { client, start, end, csv: csvText },
      });
      if (signal.aborted || seq !== requestSeq) return;
      currentResult = res;
      renderResult();
      toast('已完成只读核对');
    } catch (err) {
      if (signal.aborted || seq !== requestSeq) return;
      currentResult = null;
      q('[data-result-panel]').hidden = true;
      errEl.textContent = err.message || '核对失败';
    } finally {
      if (!signal.aborted) {
        busy = false;
        btn.disabled = false;
        btn.textContent = '只读核对';
      }
    }
  }

  function clearReadiness() {
    readinessSeq++;
    const el = q('[data-ready-result]');
    if (el) el.innerHTML = '';
  }

  async function runReadiness() {
    const seq = ++readinessSeq;
    const resultEl = q('[data-ready-result]');
    const params = new URLSearchParams();
    for (const [key] of READINESS_FIELDS) {
      const val = q(`[data-ready-field="${key}"]`).value;
      if (val !== '') params.set(key, val);
    }
    const code = q('[data-ready-code]').value.trim();
    if (code !== '') {
      if (!/^[0-9]{1,9}$/.test(code)) {
        resultEl.innerHTML = '<div class="ac-readiness-result blocked">平台业务码仅支持填写 1 至 9 位数字，请检查后重试。</div>';
        return;
      }
      params.set('business_code', code);
    }

    try {
      const res = await api('/api/ad-readiness' + (params.toString() ? '?' + params.toString() : ''), { signal });
      if (signal.aborted || seq !== readinessSeq) return;
      const statusLabel = READINESS_STATUS_LABELS[res.status] || res.status;
      const stepLabel = res.step ? (READINESS_STEP_LABELS[res.step] || res.step) : '';
      resultEl.innerHTML = `<div class="ac-readiness-result ${e(res.status)}">
        <strong>${e(statusLabel)}${stepLabel ? ' · 当前步骤：' + e(stepLabel) : ''}</strong>
        <p>${e(res.message)}</p>
        <small>${e(res.disclaimer)}</small>
      </div>`;
    } catch (err) {
      if (signal.aborted || seq !== readinessSeq) return;
      resultEl.innerHTML = `<div class="ac-readiness-result blocked">${e(err.message || '自查校验失败')}</div>`;
    }
  }

  function exportAnomalyCsv() {
    if (!currentResult) return;
    const anomalies = currentResult.rows.filter(r => r.status !== 'matched' || r.pending_review);
    if (!anomalies.length) {
      toast('当前结果无异常或待复核记录可导出');
      return;
    }
    const header = ['日期', '账户ID', '平台消耗(元)', 'ERP账本(元)', '差额(元)', '状态', '千川待复核']
      .map(v => csvCell(v))
      .join(',');
    const lines = anomalies.map(r => [
      csvCell(r.date),
      csvCell(r.account_id, { textId: true }),
      csvCell(centsToYuan(r.platform_cents), { numeric: true }),
      csvCell(centsToYuan(r.erp_cents), { numeric: true }),
      csvCell(centsToYuan(r.diff_cents), { numeric: true }),
      csvCell(STATUS_LABELS[r.status] || r.status),
      csvCell(r.pending_review ? '是' : '否'),
    ].join(','));
    downloadCsv(`千川异常明细_${currentResult.client}_${currentResult.start}_${currentResult.end}.csv`, [header, ...lines].join('\n'));
  }

  metaInfo = await api('/api/ad-check', { signal });
  if (signal.aborted) return;
  renderPageShell();

  q('[data-client]').onchange = () => {
    clearResult();
    if (demo) loadSample({ client: q('[data-client]').value, start: q('[data-start]').value, end: q('[data-end]').value });
  };
  q('[data-start]').onchange = () => {
    clearResult();
    if (demo) loadSample({ client: q('[data-client]').value, start: q('[data-start]').value, end: q('[data-end]').value });
  };
  q('[data-end]').onchange = () => {
    clearResult();
    if (demo) loadSample({ client: q('[data-client]').value, start: q('[data-start]').value, end: q('[data-end]').value });
  };

  if (demo) {
    q('[data-run-sample]').onclick = () => loadSample({
      client: q('[data-client]').value,
      start: q('[data-start]').value,
      end: q('[data-end]').value,
    });
    await loadSample();
  } else {
    q('[data-template]').onclick = () => {
      const day = q('[data-start]').value || metaInfo.default_date || ui.today;
      const sampleCsv = `日期,账户ID,消耗(元)\n${day},0012345678901234,123.45`;
      downloadCsv('千川消耗核对模板.csv', sampleCsv);
    };
    q('[data-file]').onchange = async ev => {
      const seq = ++fileSeq;
      clearResult();
      csvText = '';
      csvFileName = '';
      const file = ev.target.files?.[0];
      if (!file) {
        q('[data-file-name]').textContent = '未选择文件';
        return;
      }
      if (file.size > 2 * 1024 * 1024) {
        ev.target.value = '';
        q('[data-file-name]').textContent = '未选择文件';
        q('[data-form-error]').textContent = 'CSV 文件超过 2 MiB 限制。';
        return;
      }
      q('[data-file-name]').textContent = `正在读取 ${file.name}…`;
      try {
        const buf = await file.arrayBuffer();
        if (signal.aborted || seq !== fileSeq) return;
        const decoded = new TextDecoder('utf-8', { fatal: true }).decode(buf);
        if (signal.aborted || seq !== fileSeq) return;
        csvFileName = file.name;
        csvText = decoded;
        q('[data-file-name]').textContent = `${csvFileName} (${file.size} B)`;
      } catch {
        if (signal.aborted || seq !== fileSeq) return;
        csvText = '';
        csvFileName = '';
        q('[data-file-name]').textContent = '未选择文件';
        q('[data-form-error]').textContent = '无法以 UTF-8 编码读取该文件，请确认文件未损坏且为 UTF-8 格式。';
      }
    };
    q('[data-run-check]').onclick = runCheck;
  }

  q('[data-filter-status]').onchange = renderRows;
  q('[data-filter-account]').oninput = renderRows;
  q('[data-export-anomaly]').onclick = exportAnomalyCsv;
  for (const [key] of READINESS_FIELDS) {
    q(`[data-ready-field="${key}"]`).onchange = clearReadiness;
  }
  q('[data-ready-code]').oninput = clearReadiness;
  q('[data-ready-submit]').onclick = runReadiness;
  q('[data-ready-reset]').onclick = () => {
    for (const [key] of READINESS_FIELDS) q(`[data-ready-field="${key}"]`).value = '';
    q('[data-ready-code]').value = '';
    clearReadiness();
  };
}
