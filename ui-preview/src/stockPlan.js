// Preview only. Locked plans are the sole record of reservations. There is no
// second inventory counter to decrement on rerender, retry or route changes.
const keyOf = ({sku,wh}) => JSON.stringify([sku,wh])
function linesByWarehouse(lines) {
  const byKey = new Map()
  for (const line of lines) {
    const key = keyOf(line)
    const previous = byKey.get(key)
    byKey.set(key, {...line, qty:(previous?.qty || 0) + line.qty})
  }
  return [...byKey.values()]
}

export function createPlanner(products) {
  let saved = []
  let nextId = 1
  function snapshot() {
    const reserved = new Map()
    for (const plan of saved) {
      if (!plan.locked) continue
      for (const item of plan.lines) {
        const key = keyOf(item)
        reserved.set(key, (reserved.get(key) || 0) + item.qty)
      }
    }
    return products.map(product => {
      const warehouses = product.warehouses.map(w => ({
        ...w, available:w.available - (reserved.get(keyOf({sku:product.sku, wh:w.name})) || 0)
      }))
      return {...product, warehouses, available:warehouses.reduce((sum,w)=>sum+w.available,0)}
    })
  }

  // Compare competing drafts on this date. A confirmed reservation reduces
  // available inventory across the whole preview, even on a different date.
  function review(plan, stock = snapshot()) {
    return linesByWarehouse(plan.lines).map(({sku,wh,qty}) => {
      const warehouse = stock.find(p=>p.sku===sku)?.warehouses.find(w=>w.name===wh)
      const available = warehouse?.available ?? 0
      const others = [], holders = []
      for (const row of saved) {
        if (row.id===plan.id || (!row.locked && row.date!==plan.date)) continue
        const match = row.lines.find(l=>l.sku===sku && l.wh===wh)
        if (!match) continue
        const entry = {id:row.id,title:row.title,date:row.date,qty:match.qty}
        if (row.locked) holders.push(entry)
        else others.push(entry)
      }
      const total = others.reduce((n,item)=>n+item.qty,qty)
      return {sku,wh,qty,available,others,holders,total,
        invalid:!warehouse || !Number.isSafeInteger(qty) || qty<1,
        shortBy:Math.max(0,qty-available), overBy:Math.max(0,total-available)}
    })
  }

  // A transfer is a proposed edit only. Existing quantities in the destination
  // warehouse count against its capacity. Nothing is reserved until submit.
  function transfer(plan, {sku,wh}) {
    if (plan.locked || saved.some(r=>r.id===plan.id && r.locked)) return null
    const stock = snapshot()
    const checks = review(plan,stock)
    const source = checks.find(c=>c.sku===sku && c.wh===wh)
    if (!source?.shortBy || checks.some(c=>c.invalid)) return null
    const qty = source.shortBy
    const target = stock.find(p=>p.sku===sku).warehouses.find(w=>{
      const planned = checks.find(c=>c.sku===sku && c.wh===w.name)?.qty ?? 0
      return w.name!==wh && w.available-planned>=qty
    })
    if (!target) return null
    const lines = linesByWarehouse(plan.lines).flatMap(line=>{
      if (line.sku!==sku || line.wh!==wh) return [line]
      return source.available ? [{...line,qty:source.available}] : []
    })
    lines.push({sku,wh:target.name,qty})
    return {wh:target.name,qty,lines:linesByWarehouse(lines)}
  }

  function submit(plan, lock = false) {
    const title = plan.title.trim()
    if (!title || !/^\d{4}-\d\d-\d\d$/.test(plan.date) || plan.date<'1900-01-01' || plan.date>'2099-12-31' ||
        !Number.isFinite(Date.parse(plan.date)) || new Date(plan.date).toISOString().slice(0,10)!==plan.date)
      return {error:'请填写团次名称和有效的开团日。'}
    if (saved.some(row=>row.id===plan.id && row.locked)) return {error:'该团次已模拟锁定，请勿重复确认。'}
    if (lock && !plan.lines.length) return {error:'请先添加商品。'}
    const checks = review(plan)
    if (plan.lines.some(l=>!Number.isSafeInteger(l.qty) || l.qty<1) || checks.some(v=>v.invalid))
      return {error:'请核对商品、仓库和计划件数，件数须为正整数。'}
    // Inspect the latest stock synchronously before replacing the whole plan.
    if (lock && checks.some(v=>v.shortBy)) return {error:'可用库存不足，整团未锁定。请调整数量或更换仓库。'}
    const lines = Object.freeze(linesByWarehouse(plan.lines).map(Object.freeze))
    const row = Object.freeze({...plan, title, lines, locked:lock})
    saved = [...saved.filter(r=>r.id!==row.id),row]
    return {row}
  }
  return {
    create:date=>({id:nextId++, date, title:'', company:'', lines:[]}),
    reset(){saved=[]},
    list:()=>saved.slice(),
    snapshot, review, transfer, submit
  }
}
