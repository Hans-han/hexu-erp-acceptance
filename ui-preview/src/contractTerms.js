import {timestamp} from './rebateMath.js'

export const product='巨量千川'
export function newContract(client,accounts,draft){
  const {account_id,start_date,end_date}=draft
  if(!client||(account_id!==''&&!accounts.includes(account_id)))throw new Error('请选择合同适用账户。')
  if(![start_date,end_date].every(d=>Number.isFinite(timestamp(d)))||start_date>end_date)
    throw new Error('请核对合同日期，开始日期不能晚于结束日期。')
  const rate=draft.rate.trim()
  if(!/^\d{1,3}(?:\.\d{1,2})?$/.test(rate)||Number(rate)>100)
    throw new Error('返点率应在 0 至 100 之间，最多两位小数。')
  const [integer,decimal='']=rate.split('.')
  const reference=draft.reference.trim()
  if(!reference||reference.length>300)throw new Error('请填写合同编号或条款出处，最多 300 字。')
  return {action:'create',client,product,account_id,start_date,end_date,
    customer_bps:Number(integer)*100+Number(decimal.padEnd(2,'0')),reference}
}

export function contractRows(data,client){
  if(!client||data?.client!==client||data.product!==product||!Array.isArray(data.rows)||
    !data.rows.every(r=>r?.client===client&&r.product===product&&Number.isSafeInteger(r.id)&&r.id>0))return null
  return data.rows
}

export function verifiedContract(rows,change){
  if(!change)return null
  return change.action==='void'
    ? rows.find(r=>r.id===change.id&&r.void_at&&r.void_reason===change.reason)
    : rows.find(r=>!r.void_at&&['client','product','account_id','start_date','end_date','reference','customer_bps']
      .every(k=>r[k]===change[k]))
}
