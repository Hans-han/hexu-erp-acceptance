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

export function stockView(data, q = '', warehouseId = '', mode = 'all', excludeTest = false) {
  if (data?.report_error) {
    return { state: 'error', rows: [], warehouses: [], total: null };
  }
  const jk = data?.jackyun;
  if (jk && !jk.kind && Array.isArray(jk.rows)) {
    // A bounded modification-time report is not a full inventory catalog.
    const rows = jk.rows.map(r => ({...r,warehouseId:r.warehouseCode}));
    const partial = stockView({jackyun:{kind:'inventory',rows}},q,warehouseId,mode,excludeTest);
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
      const hit = [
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
    if (String(r.warehouseName ?? '').includes('测试')) {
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
    testRows, testPositive,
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
