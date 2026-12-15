import {timestamp,millis,shift,calculatePeriods} from './rebateMath.js'
export {shift,manualTrial} from './rebateMath.js'
// Fictional preview activity. Currency is always represented in fen.
export const FIRST_DAY = '2026-11-01'
export const LAST_DAY = '2026-12-14'

export const clients = [
  ['山野研究所', '个护美妆', '山野自营旗舰店', '山野护肤专营店', '3128', '6142'],
  ['有间好物', '家居百货', '有间好物旗舰店', '有间好物生活馆', '2650', '1167'],
  ['禾木生活', '日用家清', '禾木生活旗舰店', '禾木日用直播间', '7055', '8193'],
  ['南风茶事', '食品饮料', '南风茶事旗舰店', '南风茶礼专营店', '8319', '2005'],
  ['清和家居', '家居家装', '清和家居旗舰店', '清和家居日播号', '1730', '6703'],
  ['沐光户外', '运动户外', '沐光装备旗舰店', '沐光露营直播间', '1679', '8951'],
  ['谷雨食集', '休闲食品', '谷雨食集旗舰店', '谷雨零食直播间', '6306', '5079'],
  ['拾光文具', '文教办公', '拾光文具旗舰店', '拾光文具新店', '7160', '8892'],
].map(([name, industry, main, second, aid, bid], i) => ({
  id: 'c' + (i + 1), name, industry,
  accounts: [
    { id: '880000000000' + aid, name: main },
    { id: '880000000000' + bid, name: second },
  ],
}))

// Repeatable daily samples, including paused days and one new account.
// The two most recent complete weeks for the first account use fixed totals.
const firstAccount = [
  4483217, 4920575, 5392492, 4600773, 5622698, 5277706, 4702539,
  5143245, 5766311, 6021802, 4987427, 5525946, 6125987, 4929282,
]
const daily = new Map()
const amounts = [51090, 28732, 37570, 23864, 32104, 15823, 19713, 8230,
  15208, 9352, 13297, 7162, 7095, 3968, 5866, 2249]
const growthFactors = [1.1, 1.22, .92, 1.06, 1.09, 1.14, .85, .98, 1.16, 1.06, 1.10, 1.04, .92, 1.13, 1.25, 1]
clients.flatMap(c => c.accounts).forEach(({id}, index) => {
  const series = new Map()
  for (let d = 0; d < 44; d++) {
    const date = shift(FIRST_DAY, d)
    const variance = 1 + Math.sin(1.39 * d + index * 4.08) * .16 + Math.sin(2.1 * d + index * 1.7) * .08
    const factor = date >= '2026-12-08' ? growthFactors[index] : date < '2026-12-01' ? .93 : 1
    let value = Math.round(amounts[index] * 100 * factor * variance)
    if (index === 0 && d >= 30) value = firstAccount[d - 30]
    if ((index === 15 && d < 37) || (index === 7 && d === 43) || (index === 13 && d >= 41)) value = 0
    series.set(date, value)
  }
  daily.set(id, series)
})

export function spend(accountId, isoDay) {
  return daily.get(String(accountId))?.get(isoDay) ?? null
}

function readPeriod(ids, start, end) {
  const days = (timestamp(end) - timestamp(start)) / millis + 1
  const empty = { days: Number.isInteger(days) && days > 0 ? days : 0, total: null, avg: null }
  if (!ids.length || !empty.days || start < FIRST_DAY || end > LAST_DAY) return empty
  let total = 0
  for (let d = 0; d < days; d++) {
    const day = shift(start, d)
    for (const id of ids) {
      const amount = spend(id, day)
      if (amount == null) return empty
      total += amount
    }
  }
  return {days, total, avg: Math.round(total / days)}
}

export function calc(accountIds, start, end, refStart, refEnd, deductionPct = null) {
  const raw = Array.isArray(accountIds) ? accountIds : [accountIds]
  const ids = [...new Set(raw.map(String))]
  if (refEnd>=start) return calculatePeriods(null,null,0,0,deductionPct)
  const {days, total} = readPeriod(ids, start, end)
  const {days: refDays, total: refTotal} = readPeriod(ids, refStart, refEnd)
  return calculatePeriods(total,refTotal,days,refDays,deductionPct)
}
