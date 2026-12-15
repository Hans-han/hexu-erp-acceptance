export function mountContracts(host, ui, accounts, scope, onChanged) {
  if (!host || !ui.manageContracts || ui.demo) return;
  const PRODUCT = '巨量千川';
  const { api, esc, signal, toast } = ui || {};
  if (!scope?.client || scope.product !== PRODUCT || signal?.aborted) {
    host.innerHTML = '';
    return;
  }

  const client = scope.client;
  const accIds = [...new Set((accounts || [])
    .filter(a => a.client === client && a.product === PRODUCT && a.account_id)
    .map(a => a.account_id))];
  if (scope.account_id && !accIds.includes(scope.account_id)) accIds.unshift(scope.account_id);

  const initMode = scope.account_id ? 'one' : 'all';
  const initAcc = scope.account_id || accIds[0] || '';
  const today = ui.today || new Date(Date.now()+28800000).toISOString().slice(0,10);
  host.innerHTML = `<details class="hxc-box">
    <summary class="hxc-sum">
      <span>客户返点合同</span>
      <span class="hxc-tag">${esc(client)} · ${PRODUCT}</span>
    </summary>
    <div class="hxc-body">
      <div class="hxc-bar">
        <span class="hxc-hint">按激励期总消耗乘以合同费率试算。合同只用于核算，不生成付款或分录。</span>
        <button type="button" class="hxc-btn-ghost" data-rc-reload>刷新</button>
      </div>
      <div class="hxc-err" data-rc-err hidden></div>
      <div class="hxc-list" data-rc-list></div>
      <form class="hxc-form" novalidate>
        <div class="hxc-form-title">新增合同</div>
        <div class="hxc-scope">
          <label class="hxc-radio"><input type="radio" name="rc_scope" value="all" ${initMode === 'all' ? 'checked' : ''}>客户全部账户</label>
          <label class="hxc-radio"><input type="radio" name="rc_scope" value="one" ${initMode === 'one' ? 'checked' : ''} ${accIds.length ? '' : 'disabled'}>选定一户</label>
          <select aria-label="合同账户" name="rc_account" ${initMode === 'one' && accIds.length ? '' : 'disabled'}>
            ${accIds.length ? accIds.map(id => `<option value="${esc(id)}" ${id === initAcc ? 'selected' : ''}>${esc(id)}</option>`).join('') : '<option value="">无可选账户</option>'}
          </select>
        </div>
        <div class="hxc-grid">
          <label>开始日期<input type="date" name="rc_start" value="${esc(scope.start || '')}" required></label>
          <label>结束日期<input type="date" name="rc_end" value="${esc(scope.end || '')}" required></label>
          <label>客户返点率 (%)<input type="text" inputmode="decimal" name="rc_rate" placeholder="0~100，最多2位小数" required></label>
          <label class="hxc-wide">合同依据<input type="text" name="rc_ref" maxlength="200" placeholder="合同编号或条款出处（必填）" required></label>
        </div>
        <div class="hxc-form-actions">
          <button type="submit" class="hxc-btn" data-rc-submit>新增合同</button>
        </div>
        <div class="hxc-confirm" data-rc-confirm hidden></div>
      </form>
    </div>
  </details>`;

  const q = s => host.querySelector(s);
  const box = q('.hxc-box');
  const errEl = q('[data-rc-err]');
  const listEl = q('[data-rc-list]');
  const reloadBtn = q('[data-rc-reload]');
  const form = q('.hxc-form');
  const selAcc = q('[name="rc_account"]');
  const startEl = q('[name="rc_start"]');
  const endEl = q('[name="rc_end"]');
  const rateEl = q('[name="rc_rate"]');
  const refEl = q('[name="rc_ref"]');
  const submitBtn = q('[data-rc-submit]');
  const confirmEl = q('[data-rc-confirm]');

  let rows = [];
  let loaded = false;
  let loading = false;
  let busy = false;
  let loadSeq = 0;
  let pendingCreate = null;
  let voidTargetId = null;

  const isAlive = () => !signal?.aborted && box.isConnected && host.contains(box);
  const fmtBps = v => `${(Number(v || 0) / 100).toFixed(2)}%`;

  function parseRateToBps(raw) {
    const s = String(raw ?? '').trim();
    if (!/^\d+(?:\.\d{1,2})?$/.test(s)) return null;
    const [intPart, fracPart = ''] = s.split('.');
    const bps = Number(intPart) * 100 + Number(fracPart.padEnd(2, '0'));
    return Number.isSafeInteger(bps) && bps >= 0 && bps <= 10000 ? bps : null;
  }

  function rowStatus(r) {
    if (r.void_at || r.void_by) return { text: '已作废', cls: 'void', active: false };
    if (r.end_date && r.end_date < today) return { text: '已到期', cls: 'expired', active: false };
    if (r.start_date && r.start_date > today) return { text: '未开始', cls: 'pending', active: true };
    return { text: '有效', cls: 'active', active: true };
  }

  function setError(msg) {
    errEl.textContent = msg || '';
    errEl.hidden = !msg;
  }

  function setBusy(next) {
    busy = next;
    reloadBtn.disabled = busy || loading;
    submitBtn.disabled = busy || !loaded;
    for (const el of confirmEl.querySelectorAll('button')) el.disabled = busy;
    renderList();
  }

  function renderConfirm() {
    if (!pendingCreate) {
      confirmEl.hidden = true;
      confirmEl.innerHTML = '';
      return;
    }
    const p = pendingCreate;
    confirmEl.hidden = false;
    confirmEl.innerHTML = `<div class="hxc-confirm-msg">
      确认新增：<b>${esc(p.client)}</b> · ${esc(p.account_id || '客户全部账户')} · ${esc(p.start_date)} ~ ${esc(p.end_date)} · 返点 <b>${esc(fmtBps(p.customer_bps))}</b> · 依据「${esc(p.reference)}」
    </div>
    <div class="hxc-confirm-btns">
      <button type="button" class="hxc-btn" data-rc-create-ok ${busy ? 'disabled' : ''}>确认提交</button>
      <button type="button" class="hxc-btn-ghost" data-rc-create-cancel ${busy ? 'disabled' : ''}>取消</button>
    </div>`;
  }

  function renderList() {
    if (loading && !loaded) {
      listEl.innerHTML = '<div class="hxc-empty">正在加载合同记录…</div>';
      return;
    }
    if (!rows.length) {
      listEl.innerHTML = '<div class="hxc-empty">暂无返点合同记录</div>';
      return;
    }
    listEl.innerHTML = rows.map(r => {
      const st = rowStatus(r);
      const isVoided = Boolean(r.void_at || r.void_by);
      const isVoiding = voidTargetId === Number(r.id);
      return `<div class="hxc-item hxc-item-${st.cls}">
        <div class="hxc-item-top">
          <span class="hxc-badge hxc-badge-${st.cls}">${esc(st.text)}</span>
          <span>#${esc(r.id)}</span><strong class="hxc-rate">${esc(fmtBps(r.customer_bps))}</strong>
          <span class="hxc-target">公司 ID ${esc(r.company_id)} · ${esc(r.account_id ? `账户 ${r.account_id}` : '客户全部账户')}</span>
          <span class="hxc-dates">${esc(r.start_date || '')} ~ ${esc(r.end_date || '')}</span>
          ${isVoided ? '' : `<button type="button" class="hxc-btn-danger" data-rc-void-id="${esc(r.id)}" ${busy ? 'disabled' : ''}>作废</button>`}
        </div>
        <div class="hxc-item-meta">
          <span>依据：${esc(r.reference || '—')}</span>
          <span>创建：${esc(r.created_by || '—')} ${esc(r.created_at || '')}</span>
          ${isVoided ? `<span class="hxc-void-meta">作废：${esc(r.void_by || '—')} ${esc(r.void_at || '')}（原因：${esc(r.void_reason || '—')}）</span>` : ''}
        </div>
        ${isVoiding ? `<div class="hxc-void-box">
          <input type="text" class="hxc-void-input" data-rc-void-reason maxlength="200" placeholder="请输入作废原因（必填）" ${busy ? 'disabled' : ''}>
          <button type="button" class="hxc-btn-danger" data-rc-void-ok ${busy ? 'disabled' : ''}>确认作废</button>
          <button type="button" class="hxc-btn-ghost" data-rc-void-cancel ${busy ? 'disabled' : ''}>取消</button>
        </div>` : ''}
      </div>`;
    }).join('');
  }

  async function load() {
    if (!isAlive()) return;
    const seq = ++loadSeq;
    loading = true;
    submitBtn.disabled = true;
    reloadBtn.disabled = true;
    setError('');
    renderList();
    try {
      const url = `/api/rebate-contracts?client=${encodeURIComponent(client)}&product=${encodeURIComponent(PRODUCT)}`;
      const data = await api(url, { signal });
      if (!isAlive() || seq !== loadSeq) return;
      if (!Array.isArray(data?.rows) || data.client!==client || data.product!==PRODUCT) throw Error('客户合同响应不匹配，请刷新。');
      rows = data.rows;
      loaded = true;
    } catch (err) {
      if (!isAlive() || seq !== loadSeq) return;
      setError(err?.message || '合同加载失败');
    } finally {
      if (isAlive() && seq === loadSeq) {
        loading = false;
        reloadBtn.disabled = busy;
        submitBtn.disabled = busy || !loaded;
        renderList();
      }
    }
  }

  async function postAction(payload, okMsg) {
    if (busy || loading || !loaded || !isAlive()) return;
    setError('');
    setBusy(true);
    try {
      await api('/api/rebate-contracts', { method: 'POST', body: payload, signal });
      if (!isAlive()) return;
      pendingCreate = null;
      voidTargetId = null;
      renderConfirm();
      toast?.(okMsg);
      if (onChanged) onChanged();
      else await load();
    } catch (err) {
      if (!isAlive()) return;
      const msg = err?.message || '提交失败，请稍后重试';
      setError(msg);
      toast?.(msg);
    } finally {
      if (isAlive()) setBusy(false);
    }
  }

  box.addEventListener('toggle', () => {
    if (box.open && !loaded && !loading && isAlive()) load();
  });

  reloadBtn.addEventListener('click', () => {
    if (!busy && !loading && isAlive()) load();
  });

  form.addEventListener('change', e => {
    if (e.target.name === 'rc_scope') {
      selAcc.disabled = e.target.value !== 'one' || !accIds.length;
    }
    pendingCreate = null;
    renderConfirm();
    setError('');
  });

  form.addEventListener('input', () => {
    if (pendingCreate) {
      pendingCreate = null;
      renderConfirm();
    }
    setError('');
  });

  form.addEventListener('submit', e => {
    e.preventDefault();
    if (busy || loading || !loaded || !isAlive()) return;
    setError('');
    const mode = form.querySelector('input[name="rc_scope"]:checked')?.value || 'all';
    const account_id = mode === 'one' ? selAcc.value : '';
    if (mode === 'one' && !account_id) return setError('请选择具体账户');
    const start_date = startEl.value;
    const end_date = endEl.value;
    if (!start_date || !end_date) return setError('请填写完整的合同起止日期');
    if (start_date > end_date) return setError('合同开始日期不得晚于结束日期');
    const customer_bps = parseRateToBps(rateEl.value);
    if (customer_bps === null) return setError('客户返点率需为 0~100 的数字，最多两位小数');
    const reference = refEl.value.trim();
    if (!reference) return setError('必须提供合同编号或条款出处');

    pendingCreate = {
      action: 'create',
      client,
      product: PRODUCT,
      account_id,
      start_date,
      end_date,
      customer_bps,
      reference,
    };
    renderConfirm();
  });

  confirmEl.addEventListener('click', e => {
    if (e.target.closest('[data-rc-create-ok]') && pendingCreate) {
      postAction(pendingCreate, '已新增客户返点合同');
    } else if (e.target.closest('[data-rc-create-cancel]')) {
      pendingCreate = null;
      renderConfirm();
    }
  });

  listEl.addEventListener('click', e => {
    if (busy || loading || !loaded || !isAlive()) return;
    const voidBtn = e.target.closest('[data-rc-void-id]');
    if (voidBtn) {
      voidTargetId = Number(voidBtn.dataset.rcVoidId);
      setError('');
      renderList();
      listEl.querySelector('[data-rc-void-reason]')?.focus();
      return;
    }
    if (e.target.closest('[data-rc-void-cancel]')) {
      voidTargetId = null;
      setError('');
      renderList();
      return;
    }
    if (e.target.closest('[data-rc-void-ok]') && voidTargetId != null) {
      const input = listEl.querySelector('[data-rc-void-reason]');
      const reason = input?.value.trim() || '';
      if (!reason) {
        setError('请填写作废原因');
        input?.focus();
        return;
      }
      postAction({ action: 'void', id: voidTargetId, reason }, '合同已作废');
    }
  });
}
