import {clients,spend,shift} from './model.js'
import {idsOf,cost,growth,mtd} from './reporting.js'

const normalize = value => String(value ?? '').toLowerCase().replace(/\s+/g, '')

function matchesQuery(client, account, raw, compact) {
  if (!raw) return true
  const fields = [client.name, account.name, account.id]
  for (const field of fields) {
    const lower = String(field ?? '').toLowerCase()
    if (lower.includes(raw) || lower.replace(/\s+/g, '').includes(compact)) return true
  }
  return fields.join(' ').toLowerCase().includes(raw)
}

function summarize(ids, day, prevDay) {
  const today = cost(ids, day)
  const change = today == null ? null : growth(today, cost(ids, prevDay))
  const month = mtd(ids, day)
  return { today, change, month }
}

function compareTodayDesc(a, b) {
  const av = a.full.today
  const bv = b.full.today
  if (av == null && bv == null) return 0
  if (av == null) return 1
  if (bv == null) return -1
  return bv - av
}

export function adDirectory(day, q = '', activeOnly = false, source = clients) {
  const raw = String(q ?? '').trim().toLowerCase()
  const compact = normalize(raw)
  let prevDay
  const getPrevDay = () => (prevDay ??= shift(day, -1))
  const rows = []
  const companies = []

  for (const client of source) {
    const matches = []
    for (const account of client.accounts) {
      if (!matchesQuery(client, account, raw, compact)) continue
      if (activeOnly && !(spend(account.id, day) > 0)) continue
      const row = { ...account, client }
      matches.push(row)
      rows.push(row)
    }
    if (!matches.length) continue

    const allIds = idsOf(client)
    const prev = getPrevDay()
    const full = summarize(allIds, day, prev)
    const matched = matches.length === client.accounts.length
      ? { ...full }
      : summarize(matches.map(account => account.id), day, prev)

    companies.push({ ...client, matches, full, matched })
  }

  companies.sort(compareTodayDesc)
  return { rows, companies }
}
