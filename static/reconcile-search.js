const FOLD_SEP = /[\s\u00A0\u200B-\u200D\uFEFF\-–—―−‐‑‒_]+/g;
const ID_SEP = /[\s\u00A0\u200B-\u200D\uFEFF\-–—―−‐‑‒_,，:：]+/g;
const SEP_ONLY = /^[\s\u00A0\u200B-\u200D\uFEFF\-–—―−‐‑‒_,，:：.。;；/\\|·・]+$/;
const ID_PREFIX = /^(?:(?:投放|广告主|千川)?(?:账户|账号|客户)?\s*(?:id|编号)?\s*[:：]|(?:(?:投放|广告主|千川)?(?:账户|账号)\s*id|id)\s*[:：]?\s+)/i;

const fold = s => String(s ?? '').normalize('NFKC').toLowerCase();
const clip = (s, n = 30) => {
  const t = String(s ?? '');
  return t.length > n ? t.slice(0, n) + '…' : t;
};

export function matches(row, term, exact = '') {
  if (!row) return false;
  const raw = String(term ?? '');
  const ex = String(exact ?? '');
  const id = String(row.advertiser_id ?? '');
  if (ex && raw.trim() === ex) return id === ex;
  const trimmed = fold(raw).trim();
  if (!trimmed) return true;
  if (SEP_ONLY.test(trimmed)) return false;
  const qName = trimmed.replace(FOLD_SEP, '');
  const qId = trimmed.replace(ID_PREFIX, '').replace(ID_SEP, '');
  if (!qName && !qId) return false;
  const names = [row.customer, row.advertiser_name, row.company_id, ...(row.aliases || [])];
  const normId = fold(id).replace(ID_SEP, '');
  return Boolean((qName && names.some(name => fold(name).replace(FOLD_SEP, '').includes(qName))) || (qId && normId.includes(qId)) || (qName && normId.includes(qName)));
}

export function searchMarkup(e, state = {}) {
  return `<div class="rc-query"><label>搜索账户<input type="search" maxlength="100" data-search value="${e(state.term || '')}" autocomplete="off" placeholder="客户名、投放名称、ID 或尾号"></label><button type="button" class="rc-find" data-find>搜索</button></div>`;
}

function rankDirectory(dir, term) {
  const raw = String(term ?? '').trim();
  const f = fold(raw);
  const qName = f.replace(FOLD_SEP, '');
  const qId = f.replace(ID_PREFIX, '').replace(ID_SEP, '');
  const list = raw ? dir.filter(item => matches(item, raw, '')) : dir.slice();
  const tier = item => {
    if (!raw) return 0;
    const id = String(item.advertiser_id ?? '');
    const normId = fold(id).replace(ID_SEP, '');
    const normCust = fold(item.customer).replace(FOLD_SEP, '');
    if (id === raw || (qId && normId === qId)) return 1;
    if (qName && normCust === qName) return 2;
    if ((qId && normId.startsWith(qId)) || (qName && normCust.startsWith(qName))) return 3;
    return 4;
  };
  list.sort((a, b) => {
    const dt = tier(a) - tier(b);
    if (dt) return dt;
    const da = a.latest_day ? 0 : 1;
    const db = b.latest_day ? 0 : 1;
    if (da !== db) return da - db;
    const dc = String(b.latest_day || '').localeCompare(String(a.latest_day || ''));
    if (dc) return dc;
    return String(a.advertiser_id || '').localeCompare(String(b.advertiser_id || ''));
  });
  return list;
}

export function mountSearch({ root, e, data, state, directory, select, draw }) {
  const input = root.querySelector('[data-search]');
  const statusEl = root.querySelector('[data-status]');
  const findBtn = root.querySelector('[data-find]');
  const host = root.querySelector('[data-lookup]');

  const dir = Array.isArray(directory) ? directory : null;
  const demo = data?.demo === true;
  const day = String(data?.day ?? '');
  let expanded = false;
  let picks = [];

  const renderCandidate = item => {
    const cust = e(clip(item.advertiser_name || item.customer || '未命名客户', 28));
    const id = e(clip(item.advertiser_id || '', 32));
    if (!item.latest_day) {
      return `<div class="rc-lookup-item is-pending"><strong>${cust}</strong><small>${id}</small><span>已登记 · 尚无日耗记录</span></div>`;
    }
    const idx = picks.length;
    picks.push(item);
    return `<button type="button" class="rc-lookup-item" data-pick="${idx}"><strong>${cust}</strong><small>${id}</small><span>查看 ${e(item.latest_day)}</span></button>`;
  };

  function render(matched, visible) {
    const term = input.value.trim();
    const filtered = statusEl.value !== 'all';
    const blocked = matched > 0 && !visible;
    const needsList = expanded || (!matched && Boolean(term));
    const found = dir && needsList ? rankDirectory(dir, term).filter(r => !state.exact || r.advertiser_id === state.exact) : [];
    const actions = [];
    picks = [];
    let list = [];
    let hint;

    if (blocked) {
      hint = '当天有 ' + matched + ' 个账户符合搜索条件，但不符合「' +
        e(statusEl.selectedOptions[0].textContent) + '」筛选。';
    } else if (!matched) {
      if (!dir) {
        hint = '当天没有匹配记录。跨日目录暂时无法加载，请点击「刷新」重试。';
      } else if (!term) {
        hint = e(day) + (demo ? ' 没有样例数据，请选择有记录的日期。' : ' 暂无已同步的日耗，请检查同步进度或选择其他日期。');
      } else if (found.length) {
        hint = found.some(r => r.latest_day)
          ? e(day) + ' 没有匹配记录。选择下方账户，跳至该户最近有数据的一天。'
          : '账户已登记，尚无已同步的千川日耗。';
      } else {
        hint = demo
          ? '演示站只含 ' + dir.length + ' 个样例账户，无法查询真实投放账户。可选择下方样例体验。'
          : '在你的授权范围内没有找到该账户。请核对投放账户 ID、客户归属和同步状态。';
      }
      if (demo && dir && !found.length) list = dir.slice(0, 4);
    } else if (term) {
      hint = '当天匹配 ' + matched + ' 个账户' + (filtered ? '，筛选后显示 ' + visible + ' 个' : '') + '。';
    } else {
      hint = demo ? '演示站仅含 ' + (dir?.length ?? data.rows.length) + ' 个样例账户。' : '输入关键词筛选当天，点击「搜索」查看其他日期的记录。';
      const sample = demo && !expanded && !filtered && dir?.find(x => x.latest_day);
      if (sample) {
        picks.push(sample);
        actions.push('<button type="button" data-pick="0">试搜 ' + e(sample.advertiser_id) + '</button>');
      }
    }
    if (found.length) {
      list = found.slice(0, 6);
      if (expanded && matched) hint = '跨日期找到 ' + found.length + ' 个账户。选择账户查看最近有数据的一天。';
      if (found.length > list.length) hint += ' 已显示前 6 个，请补充关键词缩小范围。';
    } else if (expanded && !dir && matched) {
      hint = '跨日目录加载失败，目前只显示当天记录。请点击「刷新」重试。';
    }
    if (expanded && matched) actions.push('<button type="button" data-close-panel>收起</button>');
    if (filtered) actions.push('<button type="button" data-reset-status>显示全部状态</button>');
    if (term) actions.push('<button type="button" data-clear-term>清空搜索</button>');
    host.innerHTML = '<div class="rc-lookup' + (visible ? '' : ' is-empty') +
      '"><div class="rc-lookup-head"><span>' + hint + '</span>' + actions.join('') + '</div>' +
      (list.length ? '<div class="rc-lookup-list">' + list.map(renderCandidate).join('') + '</div>' : '') + '</div>';
  }

  input.oninput = () => {
    state.exact = '';
    expanded = false;
    draw();
  };
  input.onkeydown = ev => {
    if (ev.key !== 'Enter' || ev.isComposing || ev.keyCode === 229) return;
    ev.preventDefault();
    findBtn.click();
  };
  findBtn.onclick = () => { expanded = true; draw(); };
  host.onclick = ev => {
    const btn = ev.target.closest('button');
    if (!btn) return;
    expanded = false;
    if (btn.hasAttribute('data-pick')) {
      const item = picks[Number(btn.dataset.pick)];
      if (item?.latest_day) select(item.advertiser_id, item.latest_day);
      return;
    }
    if (btn.hasAttribute('data-clear-term')) {
      input.value = '';
      state.exact = '';
    }
    if (btn.hasAttribute('data-reset-status')) statusEl.value = 'all';
    draw();
    input.focus();
  };
  return render;
}
