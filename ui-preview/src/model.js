import {validPeriodLengths} from './viewScope.js'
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

const millis = 86400000
function timestamp(day) {
  if (typeof day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return NaN
  const ms = Date.parse(day + 'T00:00:00Z')
  return Number.isFinite(ms) && new Date(ms).toISOString().slice(0, 10) === day ? ms : NaN
}

export function shift(isoDay, n) {
  const ms = timestamp(isoDay) + n * millis
  if (!Number.isSafeInteger(n) || !Number.isFinite(ms) || Math.abs(ms) > 8640000000000000) return ''
  return new Date(ms).toISOString().slice(0, 10)
}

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

function roundFraction(numerator, denominator) {
  return Number((numerator * 2n + denominator) / (denominator * 2n))
}

function awards(total, prior, days, priorDays) {
  const t = BigInt(total), p = BigInt(prior), d = BigInt(days), pd = BigInt(priorDays)
  const diff = t * pd - p * d
  if (diff <= 0n) return { growthBonus: 0, incrementBonus: 0 }
  // Use the exact daily-average ratio, with 1% at 15% growth.
  const growthBonus = diff * 20n >= 3n * p * d
    ? roundFraction(t, 100n)
    : roundFraction(t * diff, 15n * p * d)
  const incrementBonus = roundFraction(diff * 3n, pd * 200n)
  return { growthBonus, incrementBonus }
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

function fee(total, input) {
  if (input == null || String(input).trim() === '') return null
  const raw = String(input).trim()
  if (!/^(?:\d{1,3}(?:\.\d{0,10})?|\.\d{1,10})$/.test(raw)) return NaN
  const [integer, fraction = ''] = raw.split('.')
  const basis = 10n ** BigInt(fraction.length) * 100n
  const numerator = BigInt(integer + fraction)
  if (numerator > basis) return NaN
  return total == null ? null : roundFraction(BigInt(total) * numerator, basis)
}

export function calc(accountIds, start, end, refStart, refEnd, deductionPct = null) {
  const raw = Array.isArray(accountIds) ? accountIds : [accountIds]
  const ids = [...new Set(raw.map(String))]
  if (refEnd>=start) return calculatePeriods(null,null,0,0,deductionPct)
  const {days, total} = readPeriod(ids, start, end)
  const {days: refDays, total: refTotal} = readPeriod(ids, refStart, refEnd)
  return calculatePeriods(total,refTotal,days,refDays,deductionPct)
}

export function manualTrial(amount,prior,days,refDays,pct) {
  const cents=raw=>{
    const text=String(raw).trim().replaceAll('，',',')
    if(!/^(?:\d{1,10}|[0-9]{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?$/.test(text))return null
    const [integer,fraction='']=text.replaceAll(',','').split('.')
    if(integer.length>10)return null
    return Number(integer)*100+Number(fraction.padEnd(2,'0'))
  }
  return calculatePeriods(cents(amount),cents(prior),days,refDays,pct)
}

function calculatePeriods(total,refTotal,days,refDays,deductionPct) {
  if(!validPeriodLengths(days,refDays)){
    return {days:0,refDays:0,invalidPeriod:true,missing:true,zeroBase:false,invalidPct:false,
      total:null,refTotal:null,avg:null,refAvg:null,deduction:null,growth:null,
      growthBonus:null,incrementBonus:null,bonus:null,profit:null}
  }
  const avg=total==null?null:Math.round(total/days)
  const refAvg=refTotal==null?null:Math.round(refTotal/refDays)
  const missing = total == null || refTotal == null
  const zeroBase = !missing && refTotal === 0
  const charge = fee(total, deductionPct)
  const invalidPct = Number.isNaN(charge)
  const deduction = invalidPct ? null : charge
  const common = {days, refDays, total, refTotal, avg, refAvg, missing, zeroBase, invalidPct, deduction,
    growth: null, growthBonus: null, incrementBonus: null, bonus: null, profit: null}
  if (missing) return common

  function result(growthBonus, incrementBonus) {
    const bonus = growthBonus + incrementBonus
    return {...common, growthBonus, incrementBonus, bonus, profit: deduction == null ? null : bonus - deduction}
  }

  if (zeroBase) {
    // Reference spend is known zero. The two possible policies remain separate.
    const increment = roundFraction(BigInt(total) * 21n, 2000n)
    const maximum = roundFraction(BigInt(total) * 7n, 1000n)
    return {...common, incrementBonus: increment, scenarios: [result(0, increment), result(maximum, increment)]}
  }
  const {growthBonus, incrementBonus} = awards(total, refTotal, days, refDays)
  const growth = 100 * (total * refDays - refTotal * days) / (refTotal * days)
  return {...result(growthBonus, incrementBonus), growth}
}
