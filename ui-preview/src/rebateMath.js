// Stateless 2026 calculations. All amounts enter and leave in integer fen.
import {validPeriodLengths} from './viewScope.js'

export const millis = 86400000
export function timestamp(day) {
  if (typeof day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return NaN
  const ms = Date.parse(day + 'T00:00:00Z')
  return Number.isFinite(ms) && new Date(ms).toISOString().slice(0, 10) === day ? ms : NaN
}

export function shift(isoDay, n) {
  const ms = timestamp(isoDay) + n * millis
  if (!Number.isSafeInteger(n) || !Number.isFinite(ms) || Math.abs(ms) > 8640000000000000) return ''
  return new Date(ms).toISOString().slice(0, 10)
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

export function calculatePeriods(total,refTotal,days,refDays,deductionPct) {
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
    // Match ad_profit: round each award to fen, then discount their sum.
    // Display the extra discounted amount in the full-growth scenario so the
    // two components always add up to the displayed platform total.
    const grossIncrement = roundFraction(BigInt(total) * 15n, 1000n)
    const grossGrowth = roundFraction(BigInt(total), 100n)
    const discount = amount => roundFraction(BigInt(amount) * 7n, 10n)
    const increment = discount(grossIncrement)
    const maximum = discount(grossIncrement + grossGrowth) - increment
    return {...common, incrementBonus: increment, scenarios: [result(0, increment), result(maximum, increment)]}
  }
  const {growthBonus, incrementBonus} = awards(total, refTotal, days, refDays)
  const growth = 100 * (total * refDays - refTotal * days) / (refTotal * days)
  return {...result(growthBonus, incrementBonus), growth}
}
