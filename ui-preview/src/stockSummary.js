import {parseUseQty} from './liveTrade.js'
import {countedByPiece, stockUnit} from './stockDisplay.js'

const totalOrder = ['deficit', 'out', 'unknown', 'empty']
const alertOrder = ['deficit', 'out', 'low', 'unknown', 'normal']
const quantityAlerts = new Set(['deficit', 'out', 'low'])
const quantities = ['useQuantity', 'currentQuantity', 'lockedQuantity']
const id = v => typeof v === 'string' ? v.trim() : Number.isSafeInteger(v) ? String(v) : ''

// inventory_catalog preserves up to 16 decimal places on current and locked stock.
// Keep exact quantities across both rollups, including when a field is missing.
const scale = 10n ** 16n
function decimal(value) {
  if (Number.isSafeInteger(value)) return BigInt(value) * scale
  if (typeof value !== 'string' && typeof value !== 'number') return null
  const parts = /^(-?)(\d{1,16})(?:\.(\d{1,16}))?$/.exec(String(value).trim())
  if (!parts) return null
  return BigInt(parts[1] + parts[2] + (parts[3] || '').padEnd(16, '0'))
}

function display(total) {
  if (total === null) return null
  const integer = total / scale
  if (total % scale === 0n) return Number.isSafeInteger(Number(integer)) ? Number(integer) : String(integer)
  const digits = String(total < 0n ? -total : total).padStart(17, '0')
  return (total < 0n ? '-' : '') + digits.slice(0, -16) + '.' + digits.slice(-16).replace(/0+$/, '')
}

function add(target, values) {
  for (const k of quantities) {
    // A partial unit subtotal covers complete SKUs only, never selected warehouses
    // within an incomplete SKU. Its full total stays unavailable.
    if (target.partial && values[k] === null) {
      target.partial[k] ??= {missing: 0}
      target.partial[k].missing++
    } else {
      target[k] = target[k] === null || values[k] === null ? null : (target[k] ?? 0n) + values[k]
    }
  }
}
function finish(target) {
  for (const k of quantities) {
    const value = display(target[k] ?? null)
    const partial = target.partial?.[k]
    if (partial) partial.sum = value
    target[k] = partial ? null : value
  }
}

// Only describe the inventory evidence. A lock alone does not identify its order.
function warehouseIssue(row, use, current, locked) {
  let reason
  if (current < 0) reason = '现存为负'
  else if (current === null || locked === null) reason = '现存或锁定未提供'
  else if (locked < 0 || current - locked !== use) reason = '请核对可用量'
  else reason = current === 0n ? '现存为零，仍有锁定' : '锁定超过现存'
  return {row, reason, current: display(current), locked: display(locked), use: display(use)}
}

function classify(group, threshold, incomplete) {
  let active = false, invalidLock = false
  group.issues = []
  const warehouses = new Set()
  for (const row of group.rows) {
    const wh = id(row.warehouseId)
    if (wh) warehouses.add(wh)
    const use = decimal(parseUseQty(row.useQuantity))
    const current = decimal(row.currentQuantity), locked = decimal(row.lockedQuantity)
    // Record warehouse exceptions separately from the SKU's net availability.
    if (use < 0 || current < 0) group.issues.push(warehouseIssue(row, use, current, locked))
    invalidLock ||= locked < 0
    active ||= use > 0 || current > 0 || locked > 0
    add(group, {useQuantity: use, currentQuantity: current, lockedQuantity: locked})
  }
  group.warehouseCount = warehouses.size
  if (incomplete || warehouses.size !== group.rows.length) {
    for (const k of quantities) group[k] = null
    return ['unknown', '货主、仓库、规格或单位缺失，或分仓记录重复，请查明细']
  }
  if (group.useQuantity === null) return ['unknown', '部分仓库缺少有效的正品可用量']
  if (group.useQuantity < 0n) return ['deficit', '所选仓库正品可用合计为负']
  if (invalidLock) return ['unknown', '分仓锁定量为负，请核对分仓']
  if (group.useQuantity === 0n) {
    if (active || group.issues.length) return ['out', '有库存或锁定记录，正品可用合计为零']
    return ['empty', group.currentQuantity === null || group.lockedQuantity === null
      ? '正品可用为零，现存或锁定资料不全' : '现存、锁定和正品可用均为零']
  }
  return group.useQuantity <= BigInt(threshold) * scale
    ? ['low', '正品可用不超过预警值'] : ['normal', '正品可用高于预警值']
}

const modes = new Set(['total', 'alerts', 'negative', 'deficit', 'out', 'low', 'positive', 'unknown', 'empty'])

function byAvailability(a, b) {
  const ap = a.useQuantity > 0, bp = b.useQuantity > 0
  if (ap && bp) {
    // A complete sum may exceed Number.MAX_SAFE_INTEGER.
    const x = BigInt(a.useQuantity), y = BigInt(b.useQuantity)
    return x === y ? 0 : x > y ? -1 : 1
  }
  if (ap !== bp) return ap ? -1 : 1
  return totalOrder.indexOf(a.status) - totalOrder.indexOf(b.status)
}

function byAlert(a, b) {
  // Keep warehouse exceptions together in source order, even across changes of threshold.
  if (a.issues.length || b.issues.length) return Number(!!b.issues.length) - Number(!!a.issues.length)
  return alertOrder.indexOf(a.status) - alertOrder.indexOf(b.status)
}

function matchesMode(group, mode) {
  if (mode === 'total') return true
  if (mode === 'alerts') return group.issues.length > 0 || quantityAlerts.has(group.status)
  if (mode === 'negative') return group.issues.length > 0
  if (mode === 'positive') return group.useQuantity > 0
  return group.status === mode
}

function addUnit(byUnit, group) {
  const unitName = stockUnit(group)
  if (!unitName) return
  if (!byUnit.has(unitName)) byUnit.set(unitName, {unitName, groups: 0, partial: {}})
  const unit = byUnit.get(unitName)
  unit.groups++
  add(unit, group)
}

function finishUnits(byUnit) {
  const units = [...byUnit.values()].sort((a, b) => b.groups - a.groups)
  units.forEach(finish)
  return units
}

// Call on the entire filtered catalog before applying alert filters or pagination.
export function stockSummary(rows, threshold = 10, mode = 'total') {
  if (!/^\d{1,9}$/.test(String(threshold)) || !['string', 'number'].includes(typeof threshold)) threshold = 10
  threshold = Number(threshold)
  if (!modes.has(mode)) mode = 'total'
  const bySku = new Map(), byUnit = new Map(), warehouses = new Set()
  for (const [index, row] of rows.entries()) {
    const ownerId = id(row.ownerId), skuId = id(row.skuId), unitName = id(row.unitName)
    const warehouse = id(row.warehouseId)
    if (warehouse) warehouses.add(warehouse)
    // Neither a shared barcode nor an empty identity establishes a match.
    const key = ownerId && skuId && unitName
      ? JSON.stringify([ownerId, skuId, unitName]) : 'unresolved-' + index
    if (!bySku.has(key)) {
      const {ownerName, goodsNo, goodsName, skuName, skuBarcode} = row
      bySku.set(key, {key, ownerId, ownerName, skuId, unitName, goodsNo, goodsName, skuName, skuBarcode, rows: []})
    }
    bySku.get(key).rows.push(row)
  }

  const groups = [...bySku.values()]
  const stats = {total: groups.length, alerts: 0, negative: 0, deficit: 0, unknown: 0, out: 0, low: 0, normal: 0, empty: 0, positive: 0}
  const scopedGroups = [], scopedByUnit = new Map(), scopedWarehouses = new Set()
  let scopedRows = 0
  for (const group of groups) {
    const {ownerId, skuId, unitName} = group
    // Leave identity and binding rows unchanged. Never project a single
    // warehouse's verified unit onto unverified or conflicting rows.
    const first = group.rows[0]
    if (ownerId && skuId && countedByPiece(first) && group.rows.every(r =>
      countedByPiece(r) && r.displaySpec === first.displaySpec &&
      r.goodsNo === first.goodsNo && r.skuBarcode === first.skuBarcode)) {
      group.displayUnit = first.displayUnit
      group.displaySpec = first.displaySpec
    }
    const [status, reason] = classify(group, threshold, !ownerId || !skuId || !unitName)
    group.status = status
    group.reason = reason
    stats[status]++
    if (group.issues.length) stats.negative++
    if (matchesMode(group, 'alerts')) stats.alerts++
    if (group.useQuantity > 0) stats.positive++
    addUnit(byUnit, group)
    if (mode !== 'total' && matchesMode(group, mode)) {
      scopedGroups.push(group)
      addUnit(scopedByUnit, group)
      scopedRows += group.rows.length
      for (const row of group.rows) {
        const warehouse = id(row.warehouseId)
        if (warehouse) scopedWarehouses.add(warehouse)
      }
    }
    finish(group)
  }
  groups.sort(byAvailability)
  const units = finishUnits(byUnit)
  const scoped = mode === 'total'
    ? {groups, units, warehouses: warehouses.size, totalRows: rows.length}
    : {
      groups: scopedGroups.sort(mode === 'positive' ? byAvailability : byAlert),
      units: finishUnits(scopedByUnit),
      warehouses: scopedWarehouses.size,
      totalRows: scopedRows,
    }
  return {groups, stats, units, warehouses: warehouses.size, totalRows: rows.length, threshold, scoped}
}
