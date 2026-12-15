// One calendar and one set of account IDs for every entry point. All values are fen.
import {clients,shift,spend,calc,FIRST_DAY,LAST_DAY} from './model.js'

export const idsOf = client => client.accounts.map(account => account.id)
export const allIds = clients.flatMap(idsOf)
export const accountList = clients.flatMap(client=>client.accounts.map(a=>({...a,client})))
export const growth = (n,base) => base && n!=null ? 100*(n/base-1) : null
export const dates = (day,n) => Array.from({length:n},(_,i)=>shift(day,i+1-n))
export const monthStart = day => day.slice(0,8)+'01'
export const defaults = (day,n=7) => ({
  start:shift(day,1-n),end:day,refStart:shift(day,1-2*n),refEnd:shift(day,-n)
})
export function period(ids,day,range=null,pct=null) {
  const {start,end,refStart,refEnd} = range || defaults(day)
  return calc(ids,start,end,refStart,refEnd,pct)
}
export function cost(ids,day) {
  if (!ids.length || day<FIRST_DAY || day>LAST_DAY) return null
  let sum=0
  for (const id of new Set(ids)) {
    const v=spend(id,day)
    if (v==null) return null
    sum+=v
  }
  return sum
}
export function mtd(ids,day) {
  const days=dates(day,Number(day.slice(-2)))
  if (!days.length || days[0]!==monthStart(day)) return null
  let sum=0
  for (const date of days) {
    const value=cost(ids,date)
    if(value==null) return null
    sum+=value
  }
  return sum
}
