export function parseUseQty(v) {
  if (typeof v === 'number') return Number.isSafeInteger(v) ? v : null;
  if (typeof v === 'string') {
    const s = v.trim();
    if (/^-?\d+$/.test(s)) {
      const n = Number(s);
      return Number.isSafeInteger(n) ? n : null;
    }
  }
  return null;
}

function norm(v) {
  return v == null ? '' : String(v).normalize('NFKC').replace(/\s+/g, '').toLowerCase();
}

const CUR_RE = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;
const parseCurQty = (v) => {
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (typeof v !== 'string') return null;
  const s = v.trim();
  const n = CUR_RE.test(s) ? Number(s) : NaN;
  return Number.isFinite(n) ? n : null;
};
const normalizeStockMode = (m) => (m === true ? 'short' : !m ? 'all' : m);
function stockStats(rows) {
  const s = { positive: 0, zero: 0, negative: 0, unknown: 0, currentPositive: 0, currentMissing: 0 };
  for (const row of rows || []) {
    const use = parseUseQty(row?.useQuantity);
    if (!Number.isFinite(use)) s.unknown++;
    else if (use > 0) s.positive++;
    else if (use < 0) s.negative++;
    else s.zero++;
    const cur = parseCurQty(row?.currentQuantity);
    if (cur === null) s.currentMissing++;
    else if (cur > 0) s.currentPositive++;
  }
  return s;
}
function stockMatches(row, mode) {
  const m = normalizeStockMode(mode);
  if (m === 'all') return true;
  if (m === 'current') { const c = parseCurQty(row?.currentQuantity); return c !== null && c > 0; }
  const use = parseUseQty(row?.useQuantity);
  if (m === 'unknown') return !Number.isFinite(use);
  if (!Number.isFinite(use)) return false;
  return m === 'short' ? use <= 0 : m === 'positive' ? use > 0 : m === 'zero' ? use === 0 : m === 'negative' && use < 0;
}

export function resolveGroupStock(data, item) {
  const fail = (warning) => ({ row: null, warning });
  const str = (v) => (typeof v === 'string' ? v.trim() : '');
  const id = (v) => {
    if (typeof v === 'number') return Number.isSafeInteger(v) && v >= 0 ? String(v) : '';
    return typeof v === 'string' && /^\d{1,32}$/.test(v.trim()) ? v.trim() : '';
  };

  const jk = data?.jackyun;

  if (data?.report_error || jk?.report_error) return fail('库存快照异常，请重新读取。');
  const b = item?.jackyun_binding;
  if (b == null) return fail('尚未绑定吉客云库存。可按原 SKU 单独搜索，结果仅供人工核对。');
  const ownerId = id(b.ownerId), warehouseId = id(b.warehouseId), skuId = id(b.skuId);
  const bQty = id(b.quantityId), bUnit = str(b.unitName);
  if (!ownerId || !warehouseId || !skuId || !bQty || !bUnit) return fail('库存绑定资料不完整，请核对后重新绑定。');
  if (jk?.kind !== 'inventory' || !Array.isArray(jk.rows)) return fail('缺少完整的吉客云库存快照。');
  const matches = jk.rows.filter(
    (r) => id(r?.ownerId) === ownerId && id(r?.warehouseId) === warehouseId && id(r?.skuId) === skuId
  );
  if (matches.length !== 1) {
    return fail(matches.length ? '同一货主、仓库和规格匹配到多行，请复核。' : '找不到原货主、仓库和规格的库存，请复核。');
  }
  const row = matches[0];
  if (id(row.quantityId) !== bQty) return fail('库存记录标识已变化，请重新核对。');
  if (jk.rows.filter(r => id(r?.quantityId) === bQty).length !== 1) return fail('库存记录标识重复，请复核。');
  if (str(row.unitName) !== bUnit) return fail('库存单位已变化，请先核对计量单位。');
  const original = str(item.sku), current = str(row.skuBarcode);
  return { row, warning: original && original !== skuId && original !== current
    ? `条码已变化，原条码 ${original}，现条码 ${current || '未提供'}。已按原绑定定位，请复核。` : '' };
}

export function hotCheckText(report) {
  const check = report?.hot_check;
  if (!check) return '未提供锁定量复核记录，请在安排出库前核实可用量。';
  const state = {partial:'锁定量部分复核', failed:'锁定量复核失败', complete:'锁定量复核完成'}[check.state];
  return [state, `本轮 ${check.checked_barcodes}/${check.total_barcodes} 个活跃条码`,check.attempted_at,
    check.reason, check.state === 'failed' && check.last_success_at && '最近核实于 ' + check.last_success_at
  ].filter(Boolean).join(' · ');
}

export function stockRowCheck(report, row) {
  const check = report?.hot_check;
  const key = String(row.quantityId);
  if (check?.verified_ids?.includes(key)) return '本轮已核实锁定量';
  const last = check?.last_verified_at?.[key];
  return '本轮未核实锁定量' + (last ? '，上次核实于 ' + last : '，出库前请核实');
}

export const testWarehouse = row => /测试|test/i.test([row.warehouseName, row.warehouseCode].join(' '));

export function stockView(data, q = '', warehouseId = '', mode = 'all', excludeTest = false, fuzzy = false) {
  if (data?.report_error) {
    return { state: 'error', rows: [], warehouses: [], total: null };
  }
  const jk = data?.jackyun;
  if (jk && !jk.kind && Array.isArray(jk.rows)) {
    // A bounded modification-time report is not a full inventory catalog.
    const rows = jk.rows.map(r => ({...r,warehouseId:r.warehouseCode}));
    const partial = stockView({jackyun:{kind:'inventory',rows}},q,warehouseId,mode,excludeTest,fuzzy);
    return {...partial, partial:true};
  }
  if (!jk || jk.kind !== 'inventory' || !Array.isArray(jk.rows)) {
    return { state: 'unavailable', rows: [], warehouses: [], total: null };
  }

  const whMap = new Map();
  for (const r of jk.rows) {
    if (!r || r.warehouseId == null || r.warehouseId === '') continue;
    const id = String(r.warehouseId);
    if (!whMap.has(id)) {
      whMap.set(id, { id, name: r.warehouseName || r.warehouseCode || id });
    }
  }
  const warehouses = Array.from(whMap.values());

  const needle = norm(q);
  // A complete code must not pick up other SKUs with the same prefix.
  const exact = r => norm(r.goodsNo) === needle || norm(r.skuBarcode) === needle;
  const exactFound = Boolean(needle && jk.rows.some(r => r && exact(r)));
  const whFilter = warehouseId == null ? '' : String(warehouseId);
  const rows = [];
  const matchScope = [];
  let testRows = 0, testPositive = 0;
  let missing = 0;
  let short = 0;

  for (const r of jk.rows) {
    if (!r) continue;
    if (whFilter && String(r.warehouseId ?? '') !== whFilter) continue;
    if (needle) {
      const hit = exactFound && !fuzzy ? exact(r) : [
        r.goodsName,
        r.warehouseName,
        r.warehouseCode,
        r.skuName,
        r.goodsNo,
        r.skuBarcode,
        r.skuId,
      ].some((f) => norm(f).includes(needle));
      if (!hit) continue;
    }
    if (testWarehouse(r)) {
      testRows++;
      if (parseUseQty(r.useQuantity) > 0) testPositive++;
      if (excludeTest) continue;
    }
    matchScope.push(r);
    if (!stockMatches(r, mode)) continue;
    const uq = parseUseQty(r.useQuantity);
    rows.push(r);
    if (uq === null) missing += 1;
    else if (uq <= 0) short += 1;
  }

  return {
    state: 'ready',
    rows,
    warehouses,
    stats: stockStats(matchScope),
    testRows, testPositive, exactFound,
    total: jk.rows.length,
    missing,
    short,
  };
}

export function orderUrl(q = '', offset = 0, until = '') {
  const params = new URLSearchParams();
  params.set('source', 'jackyun');
  const cleanQ = String(q ?? '').trim().slice(0, 100);
  if (cleanQ) params.set('q', cleanQ);
  const rawOffset = typeof offset === 'string' && offset.trim() !== '' ? Number(offset) : offset;
  const safeOffset = typeof rawOffset === 'number' && Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0;
  params.set('offset', String(safeOffset));
  const cleanUntil = typeof until === 'string' ? until.trim() : '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(cleanUntil)) params.set('until', cleanUntil);
  return `/api/trade/orders?${params.toString()}`;
}

const asString = (value) => (typeof value === 'string' ? value : '');

const asPositiveSafeInt = (value) =>
  Number.isSafeInteger(value) && value > 0 ? value : null;

const asNonNegativeSafeInt = (value) =>
  Number.isSafeInteger(value) && value >= 0 ? value : null;

const asGiftFlag = (value) => (value === 1 ? 1 : value === 0 ? 0 : null);

export function orderRow(row) {
  const src = row && typeof row === 'object' ? row : {};

  return {
    order_no: asString(src.order_no),
    sku: asString(src.sku),
    goods_name: asString(src.goods_name),
    ordered_at: asString(src.ordered_at),
    status: asString(src.status),
    qty: asPositiveSafeInt(src.qty),
    amount_cents: asNonNegativeSafeInt(src.amount_cents),
    sale_cents: asNonNegativeSafeInt(src.sale_cents),
    allocated_cents: asNonNegativeSafeInt(src.allocated_cents),
    gift: asGiftFlag(src.gift),
  };
}

export function amountExplanation(row) {
  const { gift, sale_cents, amount_cents } = orderRow(row);

  if (sale_cents === null) {
    return '商品销售金额暂缺，金额状态未知。';
  }
  if (gift === 1 && sale_cents === 0) {
    return '该商品为赠品，商品销售金额为 0。';
  }
  if (sale_cents === 0) {
    return '该行商品销售金额为 0，原因未确认。';
  }
  if (sale_cents > 0 && amount_cents === 0) {
    return '终端销售金额与商品销售金额口径不同，请勿叠加统计。';
  }
  return null;
}
