import {parseUseQty, resolveGroupStock} from './liveTrade.js'
import {countedByPiece, stockName, stockSpec, stockUnit} from './stockDisplay.js'

export const stages = ['已发货','已签收','已确认']
export const stageName = rank => stages[rank-1] || '未设置'
const trim = value => String(value ?? '').trim()
const emptyPrices={supply:'',cost:'',retail:''}

// A draft can carry one prior quote for explicit reuse. Only the active prices can reach the API.
export function selectProduct(previous,product){
  const {sku,item_name,warehouse,supply,cost,retail}=previous
  const hasPrices=[supply,cost,retail].some(value=>trim(value))
  const priceCache=hasPrices&&trim(sku)
    ? {sku,item_name,warehouse,prices:{supply,cost,retail}}
    : previous.priceCache??null
  return {...previous,sku:product?.sku??'',item_name:product?.item_name??'',warehouse:product?.warehouse??'',
    ...emptyPrices,priceCache}
}

export function reusePrices(fields){
  return fields.priceCache?{...fields,...fields.priceCache.prices,priceCache:null}:fields
}

const bindingFields = ['ownerId','warehouseId','skuId','quantityId','unitName']
const exactBinding = (a,b) => bindingFields.every(k=>trim(a?.[k])===trim(b?.[k]))
const clock = t => t?.replace(' ','T').replace(/T(\d\d:\d\d)$/, 'T$1:00')

export function selectedItem(data,row){
  const binding = Object.fromEntries(bindingFields.map(k=>[k,trim(row[k])]))
  const sku = trim(row.skuBarcode) || binding.skuId
  const match = resolveGroupStock(data,{sku,jackyun_binding:binding})
  if(match.row!==row || match.warning)throw new Error(match.warning||'请重新选择库存记录。')
  return {sku, item_name:[stockName(row),stockSpec(row)].filter(Boolean).join(' '),
    warehouse:trim(row.warehouseName)||trim(row.warehouseCode)||binding.warehouseId,
    jackyun_binding:binding}
}

// Historical bindings do not store a display unit. Recheck the original identity
// including the barcode before using today's presentation for a saved item.
export function boundMeasure(data,item){
  const binding=item.jackyun_binding
  if(binding.unitName!=='ml')return binding.unitName
  const {row,warning}=resolveGroupStock(data,item)
  if(!warning&&countedByPiece(row)&&row.skuBarcode&&row.skuBarcode===item.sku)
    return stockUnit(row)+' · 规格 '+stockSpec(row)
  return '绑定原单位 '+binding.unitName
}

export function conflicts(groups,row,start,end,code){
  return groups.filter(g=>g.code!==code && clock(g.starts_at)<=clock(end) && clock(g.ends_at)>=clock(start)
    && g.items?.some(i=>i.jackyun_binding && ['ownerId','warehouseId','skuId'].every(
      k=>trim(row[k])===trim(i.jackyun_binding[k]))))
}

export function groupChange(mode,fields,fromStock){
  const f=Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,trim(v)]))
  const code=f.code
  if(!code)throw new Error('请填写团号。')
  const period={starts_at:clock(f.starts_at),ends_at:clock(f.ends_at)}
  if(mode!=='items'&&(!period.starts_at||!period.ends_at||period.ends_at<=period.starts_at))
    throw new Error('截团时间须晚于开团时间。')
  if(mode==='window')return {mode,code,body:{group_code:code,...period}}
  let item
  if(mode==='items'||fields.with_item){
    if(!f.item_name||!f.sku||!f.warehouse)throw new Error('请补全商品名称、SKU 和履约仓。')
    if(f.item_name.length>120)throw new Error('商品名称与规格合计超过 120 字，请精简后保存。')
    item={sku:f.sku,name:f.item_name,warehouse:f.warehouse,kind:f.kind,
      retail_cents:cents(f.retail,'开团标价',true),supply_cents:cents(f.supply,'下游供货单价'),
      cost_cents:cents(f.cost,'品牌结算单价')}
    if(fromStock){
      if(item.sku!==fromStock.sku||item.warehouse!==fromStock.warehouse)
        throw new Error('SKU 或履约仓已变更，请重新选择库存。')
      item.jackyun_binding=fromStock.jackyun_binding
    }
  }
  if(mode==='items')return {mode,code,body:{group_code:code,...item}}
  if(mode!=='groups'||!f.name||!f.brand||!f.client)throw new Error('请补全团名、上游品牌及下游客户。')
  return {mode,code,body:{code,name:f.name,client:f.client,brand:f.brand,...period,ar_node:f.ar_node,
    ap_node:f.ap_node,mechanism:f.mechanism,items:item?[item]:[]}}
}

// GET /groups returns integer stage ranks, normalized timestamps and inventory owners.
export function confirmGroupChange(group,{mode,code,body}){
  if(!group||group.code!==code)return false
  if(mode!=='items'&&(clock(group.starts_at)!==body.starts_at||clock(group.ends_at)!==body.ends_at))return false
  if(mode==='groups'&&(['name','brand','client','mechanism'].some(k=>body[k]!==group[k])||
    stageName(group.ar_node)!==body.ar_node||stageName(group.ap_node)!==body.ap_node))return false
  const item=mode==='items'?body:body.items?.[0]
  if(!item)return true
  const saved=group.items?.find(i=>i.sku===item.sku)
  return !!saved && ['name','warehouse','retail_cents','supply_cents','cost_cents'].every(k=>item[k]===saved[k])
    && saved.owner===(item.kind==='自有'?'本公司':group.brand)
    && exactBinding(item.jackyun_binding,saved.jackyun_binding)
}

export function cents(value,label,optional=false) {
  const s=trim(value)
  if(!s){
    if(optional)return null
    throw new Error(label+'不能为空')
  }
  if(!/^\d+(?:\.\d{1,2})?$/.test(s))throw new Error(label+'请输入最多两位小数的非负金额')
  const [yuan,dec='']=s.split('.')
  const total=parseInt(yuan,10)*100+parseInt(dec.padEnd(2,'0'),10)
  if(total>100000000)throw new Error(label+'不能超过 1000000 元')
  return total
}

export function stockGap(raw,row){
  const s=trim(raw)
  if(!s)return ''
  const plan=parseUseQty(s)
  if(!plan||plan<0)return '请输入正整数'
  const avail=parseUseQty(row?.useQuantity)
  if(avail==null||avail<0||!trim(row.unitName))return '请先核实可用库存和单位'
  const diff=avail-plan
  return (diff>=0?'预计余 '+diff:'缺 '+(-diff))+' '+stockUnit(row)
}
