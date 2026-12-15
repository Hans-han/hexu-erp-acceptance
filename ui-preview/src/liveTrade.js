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

export function stockView(data, q = '', warehouseId = '', shortOnly = false) {
  if (data?.report_error) {
    return { state: 'error', rows: [], warehouses: [], total: null };
  }
  const jk = data?.jackyun;
  if (jk && !jk.kind && Array.isArray(jk.rows)) {
    // A bounded modification-time report is not a full inventory catalog.
    const rows = jk.rows.map(r => ({...r,warehouseId:r.warehouseCode}));
    const partial = stockView({jackyun:{kind:'inventory',rows}},q,warehouseId,shortOnly);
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
    const uq = parseUseQty(r.useQuantity);
    if (shortOnly && (uq === null || uq > 0)) continue;
    rows.push(r);
    if (uq === null) missing += 1;
    else if (uq <= 0) short += 1;
  }

  return {
    state: 'ready',
    rows,
    warehouses,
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

export function orderRow(row) {
  const r = row && typeof row === 'object' ? row : {};
  return {
    order_no: typeof r.order_no === 'string' ? r.order_no : '',
    sku: typeof r.sku === 'string' ? r.sku : '',
    goods_name: typeof r.goods_name === 'string' ? r.goods_name : '',
    ordered_at: typeof r.ordered_at === 'string' ? r.ordered_at : '',
    status: typeof r.status === 'string' ? r.status : '',
    qty: Number.isSafeInteger(r.qty) && r.qty > 0 ? r.qty : null,
    amount_cents: Number.isSafeInteger(r.amount_cents) && r.amount_cents >= 0 ? r.amount_cents : null,
  };
}
