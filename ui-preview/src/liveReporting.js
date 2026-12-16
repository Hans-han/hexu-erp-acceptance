// Queries on the currently selected day's company/account directory. Monetary values are fen.
import {allIds, calc, companyAccounts, companyCost, ownedSpend, overviewCost, shift, spend} from './liveModel.js'

export {allIds, accountList, overviewCost} from './liveModel.js'

export function idsOf(client) {
  const ids = client.accounts.map(account => account.id)
  // A whole-company trial must detect a missing historical account even when
  // only one account is still visible. An explicit single-account trial may proceed.
  Object.defineProperty(ids, 'companyId', {value:client.id})
  return ids
}

// Display-only cohort; the trial always receives idsOf(the current client).
export function fixedCompany(companyId, day) {
  const accounts = companyAccounts(companyId,[day])
  const ids = idsOf({id:companyId, accounts})
  Object.defineProperty(ids, 'fixed', {value:true})
  return {ids, accounts, day}
}

export const growth = (value, base) => base && value!=null ? 100*(value/base-1) : null
export const dates = (day, n) => Array.from({length:n}, (_, i) => shift(day,i+1-n))
export const monthStart = day => day.slice(0,8)+'01'
export const defaults = (day,n=7) => ({
  start:shift(day,1-n), end:day, refStart:shift(day,1-2*n), refEnd:shift(day,-n)
})
export function period(ids, day, range=null, pct=null) {
  const {start,end,refStart,refEnd} = range || defaults(day)
  return calc(ids,start,end,refStart,refEnd,pct)
}

export function cost(ids, day) {
  if (ids === allIds) return overviewCost(day)
  if (ids?.companyId && !ids.fixed) return companyCost(ids.companyId, day)
  if (!ids?.length) return null
  let total = 0
  for (const id of new Set(ids)) {
    const value = ids.fixed ? ownedSpend(id,day,ids.companyId) : spend(id,day)
    if (value == null || !Number.isSafeInteger(total + value)) return null
    total += value
  }
  return total
}

export function mtd(ids, day) {
  const days = dates(day, Number(day.slice(-2)))
  if (!days.length || days[0]!==monthStart(day)) return null
  let total=0
  for (const date of days) {
    const value=cost(ids,date)
    if (value==null || !Number.isSafeInteger(total+value)) return null
    total+=value
  }
  return total
}
