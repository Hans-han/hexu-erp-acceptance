// Preview only. Locked plans are the sole record of reservations and shipments.
// There is no second inventory counter to decrement on rerender, retry or route changes.
const keyOf = ({sku, wh}) => JSON.stringify([sku, wh])
const isPositiveInt = n => Number.isSafeInteger(n) && n >= 1

function isValidDate(date) {
  return typeof date === 'string' &&
    /^\d{4}-\d\d-\d\d$/.test(date) &&
    date >= '1900-01-01' && date <= '2099-12-31' &&
    Number.isFinite(Date.parse(date)) &&
    new Date(date).toISOString().slice(0, 10) === date
}

function linesByWarehouse(lines) {
  const byKey = new Map()
  for (const line of lines) {
    const key = keyOf(line)
    const previous = byKey.get(key)
    byKey.set(key, {...line, qty: (previous?.qty || 0) + line.qty})
  }
  return [...byKey.values()]
}

function freezeCatalog(products) {
  return Object.freeze(products.map(product => Object.freeze({
    ...product,
    warehouses: Object.freeze(product.warehouses.map(w => Object.freeze({...w})))
  })))
}

function freezeLines(lines) {
  return Object.freeze(lines.map(({sku,wh,qty}) => Object.freeze({sku,wh,qty})))
}

function toDraftRow(row) {
  const {expiresAt: _ignored, ...rest} = row
  return Object.freeze({...rest, locked: false, state: 'draft'})
}

function occupiedQty(row, line) {
  if (row.state === 'draft') return 0
  if (row.state === 'cancelled') return line.shipped || 0
  return line.qty
}

function isActiveDraft(row, today) {
  return row.state === 'draft' && row.date >= today
}

function findWarehouse(stock, sku, wh) {
  return stock.find(p => p.sku === sku)?.warehouses.find(w => w.name === wh)
}

export function createPlanner(
  products,
  {today = '2026-12-15', now = Date.now, ttl = 15 * 60 * 1000} = {}
) {
  const catalog = freezeCatalog(products)
  let saved = []
  let nextId = 1

  function expire(ts = now()) {
    for (let i = 0; i < saved.length; i++) {
      const row = saved[i]
      if (row.state === 'held' && ts >= row.expiresAt) saved[i] = toDraftRow(row)
    }
  }

  function replaceRow(row) {
    saved = saved.map(item => item.id === row.id ? row : item)
    return {row}
  }

  function computeSnapshot() {
    const reserved = new Map()
    const demand = new Map()
    for (const plan of saved) {
      if (isActiveDraft(plan, today)) {
        for (const item of plan.lines) {
          const key = keyOf(item)
          demand.set(key, (demand.get(key) || 0) + item.qty)
        }
        continue
      }
      for (const item of plan.lines) {
        const qty = occupiedQty(plan, item)
        if (!qty) continue
        const key = keyOf(item)
        reserved.set(key, (reserved.get(key) || 0) + qty)
      }
    }
    return catalog.map(product => {
      const warehouses = product.warehouses.map(w => {
        const key = keyOf({sku: product.sku, wh: w.name})
        return {
          ...w,
          available: w.available - (reserved.get(key) || 0),
          demand: demand.get(key) || 0
        }
      })
      return {
        ...product,
        warehouses,
        available: warehouses.reduce((sum, w) => sum + w.available, 0),
        demand: warehouses.reduce((sum, w) => sum + w.demand, 0)
      }
    })
  }

  function computeReview(plan, stock) {
    const inputLines = Array.isArray(plan?.lines) ? plan.lines : []
    return linesByWarehouse(inputLines).map(({sku, wh, qty}) => {
      const warehouse = findWarehouse(stock, sku, wh)
      const available = warehouse?.available ?? 0
      const others = []
      const holders = []
      for (const row of saved) {
        if (row.id === plan.id) continue
        const match = row.lines.find(l => l.sku === sku && l.wh === wh)
        if (!match) continue
        if (row.state === 'draft') {
          if (row.date >= today) {
            others.push({
              id: row.id, title: row.title, company: row.company,
              date: row.date, state: row.state, qty: match.qty
            })
          }
        } else {
          const heldQty = occupiedQty(row, match)
          if (heldQty > 0) {
            holders.push({
              id: row.id, title: row.title, company: row.company,
              date: row.date, state: row.state, qty: heldQty
            })
          }
        }
      }
      const total = others.reduce((n, item) => n + item.qty, qty)
      return {
        sku, wh, qty, available, others, holders, total,
        invalid: !warehouse || !isPositiveInt(qty),
        shortBy: Math.max(0, qty - available),
        overBy: Math.max(0, total - available)
      }
    })
  }

  function snapshot() {
    expire()
    return computeSnapshot()
  }

  function review(plan, stock = undefined) {
    expire()
    return computeReview(plan, stock ?? computeSnapshot())
  }

  function transfer(plan, {sku, wh}) {
    expire()
    if (!plan || typeof plan !== 'object' || !Array.isArray(plan.lines)) return null
    if (plan.locked || (plan.state !== undefined && plan.state !== 'draft') ||
        saved.some(r => r.id === plan.id && r.state !== 'draft'))
      return null
    if (plan.lines.some(l => !l || typeof l !== 'object' || !isPositiveInt(l.qty))) return null
    const stock = computeSnapshot()
    const checks = computeReview(plan, stock)
    const source = checks.find(c => c.sku === sku && c.wh === wh)
    if (!source?.shortBy || checks.some(c => c.invalid)) return null
    const qty = source.shortBy
    const target = stock.find(p => p.sku === sku).warehouses.find(w => {
      const planned = checks.find(c => c.sku === sku && c.wh === w.name)?.qty ?? 0
      return w.name !== wh && w.available - planned >= qty
    })
    if (!target) return null
    const lines = linesByWarehouse(plan.lines).flatMap(line => {
      if (line.sku !== sku || line.wh !== wh) return [line]
      return source.available > 0 ? [{...line, qty: source.available}] : []
    })
    lines.push({sku, wh: target.name, qty})
    return {wh: target.name, qty, lines: linesByWarehouse(lines)}
  }

  function submit(plan, lock = false) {
    const ts = now()
    expire(ts)
    if (!plan || typeof plan !== 'object' || !Array.isArray(plan.lines))
      return {error: '团次数据无效。'}
    if (lock !== false && lock !== true && lock !== 'hold')
      return {error: '无效的锁定模式。'}

    const existing = saved.find(row => row.id === plan.id)
    if ((existing && existing.state !== 'draft') || plan.locked || (plan.state !== undefined && plan.state !== 'draft'))
      return {error: '请勿重复确认或改写已占用、已完结的团次。'}

    const title = typeof plan.title === 'string' ? plan.title.trim() : ''
    const company = typeof plan.company === 'string' ? plan.company.trim() : ''
    if (!title || !isValidDate(plan.date))
      return {error: '请填写团次名称和有效的开团日。'}

    if (lock) {
      if (!company) return {error: '请填写客户名称。'}
      if (plan.date < today) return {error: '开团日不能早于今天。'}
      if (!plan.lines.length) return {error: '请先添加商品。'}
    }

    if (plan.lines.some(l => !l || typeof l !== 'object' || !isPositiveInt(l.qty)))
      return {error: '请核对商品、仓库和计划件数，件数须为正整数。'}

    const checks = computeReview(plan, computeSnapshot())
    if (checks.some(v => v.invalid))
      return {error: '请核对商品、仓库和计划件数，件数须为正整数。'}
    if (lock && checks.some(v => v.shortBy))
      return {error: '可用库存不足，整团未锁定。请调整数量或更换仓库。'}

    const lines = freezeLines(linesByWarehouse(plan.lines))
    const base = {date:plan.date}
    const id = plan.id ?? nextId++
    if (!isPositiveInt(id) || !Number.isSafeInteger(id+1)) return {error:'无效的团次编号。'}
    nextId = Math.max(nextId, id+1)
    const row = lock === 'hold'
      ? Object.freeze({...base, id, title, company, lines, locked: true, state: 'held', expiresAt: ts + ttl})
      : Object.freeze({...base, id, title, company, lines, locked: lock, state: lock ? 'confirmed' : 'draft'})
    saved = [...saved.filter(r => r.id !== row.id), row]
    return {row}
  }

  function confirm(id) {
    expire()
    const existing = saved.find(r => r.id === id)
    if (!existing) return {error: '未找到指定团次。'}
    if (existing.state !== 'held') return {error: '仅有效期内的预占团次可转为确认。'}
    const {expiresAt: _ignored, ...rest} = existing
    return replaceRow(Object.freeze({...rest, locked: true, state: 'confirmed'}))
  }

  function release(id) {
    expire()
    const existing = saved.find(r => r.id === id)
    if (!existing) return {error: '未找到指定团次。'}
    if (existing.state !== 'held') return {error: '仅有效期内的预占团次可释放为草稿。'}
    return replaceRow(toDraftRow(existing))
  }

  function ship(id, sku, wh, qty) {
    expire()
    const existing = saved.find(r => r.id === id)
    if (!existing) return {error: '未找到指定团次。'}
    if (existing.state !== 'confirmed') return {error: '仅已确认的团次可模拟发货。'}
    if (!isPositiveInt(qty)) return {error: '发货件数须为正整数。'}
    const index = existing.lines.findIndex(l => l.sku === sku && l.wh === wh)
    if (index === -1) return {error: '该团次中未找到对应商品和仓库行。'}
    const line = existing.lines[index]
    const shipped = line.shipped || 0
    if (qty > line.qty - shipped) return {error: '发货件数超出该行剩余未发数量。'}
    const nextLine = Object.freeze({...line, shipped: shipped + qty})
    const lines = Object.freeze(existing.lines.map((l, i) => i === index ? nextLine : l))
    const state = lines.every(l => (l.shipped || 0) === l.qty) ? 'shipped' : 'confirmed'
    return replaceRow(Object.freeze({...existing, lines, locked: true, state}))
  }

  function cancel(id) {
    expire()
    const existing = saved.find(r => r.id === id)
    if (!existing) return {error: '未找到指定团次。'}
    if (existing.state !== 'confirmed') return {error: '仅已确认且未完结的团次可取消。'}
    return replaceRow(Object.freeze({...existing, locked: true, state: 'cancelled'}))
  }

  return {
    create: date => ({id: nextId++, date, title: '', company: '', lines: []}),
    reset() { saved = [] },
    list() { expire(); return saved.slice() },
    snapshot, review, transfer, submit, confirm, release, ship, cancel
  }
}
