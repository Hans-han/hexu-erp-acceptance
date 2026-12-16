const VALID_KINDS = new Set([
  'sales',
  'payable',
  'customer_balance',
  'supplier_balance',
]);

const VALID_STATUSES = new Set(['', 'open', 'closed', 'credit']);

const EVIDENCE_CENTS_FIELDS = [
  'amount_cents',
  'available_cents',
  'income_cents',
  'outgo_cents',
];

const MAX_OFFSET = 4000; // Per-kind snapshot limit in jky_financial.py.
const MAX_QUERY_LENGTH = 100;
const MAX_EVIDENCE_CENTS = 10000000000000;

function isPlainObject(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

function isNonNegativeSafeInteger(value) {
  return Number.isSafeInteger(value) && value >= 0;
}

function assertValidKind(kind) {
  if (typeof kind !== 'string' || !VALID_KINDS.has(kind)) {
    throw new Error('Invalid evidence kind');
  }
}

const timePattern = /^(?:[01]\d|2[0-3]):[0-5]\d$/
const stampPattern = /^\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01]) (?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$/
const stamp = value => typeof value === 'string' && stampPattern.test(value) ? value : ''

export function evidenceStatus(data, filtered=false, scoped=false) {
  const {state,sync_error,total,attempted_at,observed_at}=data
  // The API already returns Beijing wall time. Do not reinterpret it in the browser's timezone.
  if (state==='unconfigured') return {label:'尚未接入',tone:'gray',stamp:''}
  if (sync_error || state==='error') {
    const kept = state==='ready' || state==='stale'
    const base = sync_error==='pending' ? '待续采' : sync_error==='upstream_null' ? '同步异常 0030099009' : '同步失败'
    return {label:kept?base+' · 保留历史':base,tone:'amber',stamp:stamp(attempted_at)}
  }
  const time=stamp(attempted_at)||stamp(observed_at)
  if (state==='stale') return {label:'历史数据',tone:'amber',stamp:time}
  if (total===0) return {label:data.source_total!==0&&(filtered||scoped)?'无匹配':'本期无记录',tone:'gray',stamp:time}
  if (scoped&&!data.exact_unit) return {label:'已同步',tone:'green',stamp:time}
  return {label:(filtered||scoped?'匹配 ':'')+total+' 条',tone:'green',stamp:time}
}

export function pullPlanSummary(plan) {
  if (!Array.isArray(plan?.times) || !plan.times.length ||
      !plan.times.every(t=>typeof t==='string' && timePattern.test(t)) ||
      !stamp(plan.until) || typeof plan.expired!=='boolean' || typeof plan.overdue!=='boolean') return null
  if (plan.expired) return {label:'采集已到期 · '+plan.until+' 后停止更新', warning:true}
  const next = stamp(plan.next_at)
  if ((plan.next_at && !next) || next>plan.until) return null
  const time = next ? '下次计划 '+next.slice(0,16) : '截止前已无剩余计划'
  const hours = '每天 '+plan.times.join('、')+' · 截至 '+plan.until
  return {label:(plan.overdue?'采集延迟 · ':'')+time, hours, warning:plan.overdue || !next}
}

// The sales source is a separate reference, never an ERP receivable or payment.
export function completedSales(data) {
  if (data?.source!=='jackyun') throw Error('Invalid sales source')
  if (data.state==='unavailable') return {state:'unavailable'}
  const {summary,completed}=data
  if (!['ready','stale'].includes(data.state) || !stamp(data.start) || !stamp(data.end) ||
      !stamp(data.observed_at) || data.start>data.end ||
      ![summary,completed].every(s=>isNonNegativeSafeInteger(s?.orders) &&
        isNonNegativeSafeInteger(s.lines) && s.orders<=s.lines && !!s.orders===!!s.lines) ||
      completed.orders>summary.orders || completed.lines>summary.lines ||
      !isNonNegativeSafeInteger(completed.unknown_sales) || completed.unknown_sales>completed.lines ||
      (completed.unknown_sales ? completed.sale_cents!==null : !isNonNegativeSafeInteger(completed.sale_cents)))
    throw Error('Invalid sales summary')
  return data
}

export function validExactUnit(unit) {
  return isNonEmptyString(unit) && unit.length <= MAX_QUERY_LENGTH && !/(?! )[\p{C}\p{Z}]/u.test(unit);
}

export function evidenceURL(kind, q = '', offset = 0, exactUnit = null) {
  assertValidKind(kind);

  if (typeof q !== 'string') {
    throw new Error('Query must be a string');
  }
  const normalizedQ = q.trim();
  if (normalizedQ.length > MAX_QUERY_LENGTH) {
    throw new Error('Query exceeds maximum length of 100 characters');
  }

  if (!isNonNegativeSafeInteger(offset) || offset > MAX_OFFSET) {
    throw new Error(`Offset must be a safe integer between 0 and ${MAX_OFFSET}`);
  }

  const params = new URLSearchParams({
    source: 'jackyun',
    view: 'finance',
    kind,
    q: normalizedQ,
    offset: String(offset),
  });
  if (exactUnit !== null) {
    if (!validExactUnit(exactUnit) || (kind.endsWith('_balance') && normalizedQ)) {
      throw new Error('Invalid finance scope or bill number');
    }
    params.set('exact_unit', exactUnit);
  }

  return '/api/trade/orders?' + params.toString();
}

export function evidencePage(data, kind, offset = 0, exactUnit = null) {
  assertValidKind(kind);

  if (!isNonNegativeSafeInteger(offset)) {
    throw new Error('Offset must be a non-negative safe integer');
  }

  if (!isPlainObject(data)) {
    throw new Error('Evidence page data must be an object');
  }

  if (data.kind !== kind) {
    throw new Error('Evidence page kind mismatch');
  }

  if ((data.exact_unit ?? null) !== exactUnit || (exactUnit !== null && !validExactUnit(exactUnit))) {
    throw new Error('Evidence page exact_unit mismatch');
  }

  if (data.state === 'error' || data.state === 'unconfigured') {
    return data;
  }

  if (data.state !== 'ready' && data.state !== 'stale') {
    throw new Error('Invalid evidence page state');
  }

  if (
    !isNonEmptyString(data.observed_at) ||
    !isNonEmptyString(data.start) ||
    !isNonEmptyString(data.end)
  ) {
    throw new Error('Missing or invalid observed_at, start, or end');
  }

  if (!Number.isSafeInteger(data.limit) || data.limit <= 0) {
    throw new Error('Limit must be a positive safe integer');
  }

  if (!isNonNegativeSafeInteger(data.total) || data.total > MAX_OFFSET) {
    throw new Error('Total must be a non-negative safe integer');
  }

  // Older unscoped responses did not have source_total. Scoped data must
  // prove the server actually applied the full-unit filter before paging.
  if ((exactUnit !== null || data.source_total !== undefined) &&
      (!isNonNegativeSafeInteger(data.source_total) ||
       data.source_total > MAX_OFFSET || data.source_total < data.total)) {
    throw new Error('Invalid finance source total');
  }

  if (data.offset !== offset) {
    throw new Error('Evidence page offset mismatch');
  }

  if (!Array.isArray(data.rows)) {
    throw new Error('Evidence page rows must be an array');
  }

  const remaining = data.total - offset;
  const expectedRowCount = Math.max(0, Math.min(data.limit, remaining));
  if (data.rows.length !== expectedRowCount) {
    throw new Error('Evidence page rows length mismatch');
  }

  const expectedNextOffset = data.limit < remaining ? offset + data.limit : null;
  if (data.next_offset !== expectedNextOffset) {
    throw new Error('Evidence page next_offset mismatch');
  }

  const requiresBillNo = !kind.endsWith('_balance');

  for (let i = 0; i < data.rows.length; i += 1) {
    const row = data.rows[i];
    if (!isPlainObject(row)) {
      throw new Error('Evidence row must be an object');
    }

    if (
      !isNonEmptyString(row.unit) ||
      !isNonEmptyString(row.company) ||
      !isNonEmptyString(row.date)
    ) {
      throw new Error('Evidence row missing required unit, company, or date');
    }

    if (requiresBillNo && !isNonEmptyString(row.bill_no)) {
      throw new Error('Evidence row missing required bill_no');
    }
    if (exactUnit !== null && row.unit !== exactUnit) {
      throw new Error('Evidence row unit mismatch');
    }

    for (let j = 0; j < EVIDENCE_CENTS_FIELDS.length; j += 1) {
      const value = row[EVIDENCE_CENTS_FIELDS[j]];
      if (value === null || value === undefined) {
        continue;
      }
      if (
        !Number.isSafeInteger(value) ||
        value < -MAX_EVIDENCE_CENTS ||
        value > MAX_EVIDENCE_CENTS
      ) {
        throw new Error('Invalid cents value in evidence row');
      }
    }
  }

  return data;
}

export function ledgerRows(rows, scope = '', query = '', status = '') {
  if (!Array.isArray(rows)) {
    throw new Error('Ledger rows must be an array');
  }

  if (typeof scope !== 'string') {
    throw new Error('Scope must be a string');
  }

  if (typeof query !== 'string') {
    throw new Error('Query must be a string');
  }

  if (typeof status !== 'string' || !VALID_STATUSES.has(status)) {
    throw new Error('Invalid ledger status filter');
  }

  const normalizedQuery = query.trim().toLowerCase();
  const result = [];

  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i];
    if (!isPlainObject(row)) {
      throw new Error('Ledger row must be an object');
    }

    if (!isNonEmptyString(row.party)) {
      throw new Error('Ledger row party must be a non-empty string');
    }

    if (!isNonNegativeSafeInteger(row.groups)) {
      throw new Error('Ledger row groups must be a non-negative safe integer');
    }

    if (
      !Number.isSafeInteger(row.total) ||
      !Number.isSafeInteger(row.paid) ||
      !Number.isSafeInteger(row.balance)
    ) {
      throw new Error('Ledger row amounts must be safe integers');
    }

    if (BigInt(row.total) - BigInt(row.paid) !== BigInt(row.balance)) {
      throw new Error('Ledger row total - paid must equal balance');
    }

    if (scope !== '' && row.party !== scope) {
      continue;
    }

    if (
      normalizedQuery !== '' &&
      !row.party.trim().toLowerCase().includes(normalizedQuery)
    ) {
      continue;
    }

    if (status === 'open' && row.balance === 0) {
      continue;
    }

    if (status === 'closed' && row.balance !== 0) {
      continue;
    }

    if (status === 'credit' && row.balance >= 0) {
      continue;
    }

    result.push(row);
  }

  return result;
}

export function sumCents(rows, field) {
  if (
    !Array.isArray(rows) ||
    rows.length === 0 ||
    typeof field !== 'string' ||
    field.length === 0
  ) {
    return null;
  }

  let total = 0;

  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i];
    if (
      !isPlainObject(row) ||
      !Object.prototype.hasOwnProperty.call(row, field)
    ) {
      return null;
    }

    const value = row[field];
    if (!Number.isSafeInteger(value)) {
      return null;
    }

    if (
      (value > 0 && total > Number.MAX_SAFE_INTEGER - value) ||
      (value < 0 && total < Number.MIN_SAFE_INTEGER - value)
    ) {
      return null;
    }

    total += value;
  }

  return total;
}

// The snapshot API computes current totals from the same order rows. Reject a
// partial page or a response for the wrong settlement side.
export function validatedDetail(data, side) {
  if (!['ar','ap'].includes(side) || !Array.isArray(data?.rows)) throw Error('Invalid settlement')
  const total = sumCents(data.rows, side + '_cents')
  const paid = sumCents(data.rows, side === 'ar' ? 'received_cents' : 'paid_cents')
  if (total == null || paid == null || data.total !== total || data.paid !== paid ||
      !Number.isSafeInteger(data.balance) || data.balance !== total - paid) throw Error('Inconsistent settlement')
  return data
}

export function selectFunds(data, kind, day, scope = '', query = '') {
  const dateField={advances:'date',deposits:'received_on',credit:'effective_on'}[kind]
  if (!dateField || !Array.isArray(data?.rows) || (kind !== 'deposits' && data.date !== day))
    throw Error('Invalid funds response')
  const term=query.trim().toLowerCase()
  return data.rows.filter(r=>{
    if (!isNonEmptyString(r?.client)) throw Error('Missing client')
    if (scope && r.client !== scope) return false
    if (kind === 'credit' && r.limit_cents == null && !r.advances?.length) return false
    const stamp=r[dateField]
    // A customer may owe an advance without having an approved limit.
    const noLimit=kind==='credit' && r.limit_cents==null && stamp==null
    if (!noLimit && (typeof stamp !== 'string' || !/^\d{4}-\d\d-\d\d$/.test(stamp) || stamp > day)) {
      throw Error('Invalid funds date')
    }
    if (kind==='advances' && (!Number.isSafeInteger(r.amount) || !Number.isSafeInteger(r.paid) ||
        !Number.isSafeInteger(r.remaining) || r.amount-r.paid!==r.remaining))
      throw Error('Inconsistent advance')
    return !term || [r.client,r.ref,r.account_id].some(value=>String(value??'').toLowerCase().includes(term))
  })
}
