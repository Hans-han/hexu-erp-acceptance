import test from 'node:test'
import assert from 'node:assert/strict'
import {stockSummary} from '../src/stockSummary.js'
import {stockView} from '../src/liveTrade.js'

function item(skuId, warehouseId, useQuantity, extra = {}) {
  return {ownerId: '01', ownerName: '货主甲', skuId, warehouseId,
    warehouseName: '仓' + warehouseId, goodsNo: 'ABC', skuBarcode: '001',
    unitName: '个', quantityId: String(skuId) + warehouseId, useQuantity, ...extra}
}

test('搜索和仓库范围先于预警和翻页，合计、数量与下钻行可逐一勾稽', () => {
  const rows = Array.from({length: 131}, (_, i) => item(String(i), '1', i + 1))
  rows.push(item('130', '2', -2), item('130', '3', 3, {warehouseName: '测试仓'}), item('131', '2', 50, {goodsNo: 'QQ'}))
  const source = {jackyun: {kind: 'inventory', rows}}
  const filtered = stockView(source, 'a b C', '', 'all', true)
  const result = stockSummary(filtered.rows)
  assert.equal(result.totalRows, 132)
  assert.equal(result.warehouses, 2)
  assert.equal(result.stats.total, 131)
  assert.equal(result.stats.low, 10)
  assert.equal(result.stats.negative, 1)
  assert.equal(result.stats.alerts, 11)
  assert.equal(result.stats.positive, 131)
  assert.equal(result.groups[0].skuId, '130')
  assert.equal(result.groups[0].useQuantity, 129)
  assert.equal(result.groups[0].warehouseCount, 2)
  assert.deepEqual(result.groups[0].rows, [rows[130], rows[131]])
  assert.equal(result.units[0].useQuantity, 131 * 132 / 2 - 2)
  assert.equal(result.units[0].lockedQuantity, null)
  assert.equal(new Set(result.groups.flatMap(group => group.rows)).size, result.totalRows)
  assert.equal(stockSummary(stockView(source, 'ABC', '1').rows).stats.negative, 0)
  assert.equal(stockSummary(stockView(source, 'ZZ').rows).stats.total, 0)
})

test('锁定和现存保留小数精度，部分缺报不按零求和，可用大整数不舍入', () => {
  const a = item('01', '1', Number.MAX_SAFE_INTEGER, {currentQuantity: '0.1111111111111111', lockedQuantity: '0.1'})
  const b = item('01', '2', 2, {currentQuantity: '0.2', lockedQuantity: '0.2'})
  const c = item('02', '1', 5, {currentQuantity: '0.1'})
  const result = stockSummary([a, b, c])
  const group = result.groups.find(g => g.skuId === '01')
  assert.equal(group.useQuantity, '9007199254740993')
  assert.equal(group.currentQuantity, '0.3111111111111111')
  assert.equal(group.lockedQuantity, '0.3')
  assert.equal(result.units[0].lockedQuantity, null)
  assert.equal(result.units[0].currentQuantity, '0.4111111111111111')
  assert.doesNotThrow(() => JSON.stringify(result))
})

test('缺稳定标识或重复分仓不合计，不丢弃原行', () => {
  const result = stockSummary([item('1', '2', 8), item('1', '2', 9),
    item('', '2', 1), item('', '3', 7), item('2', '2', 8, {unitName: ''})])
  assert.equal(result.stats.unknown, 4)
  assert.equal(result.groups.flatMap(group => group.rows).length, 5)
  assert.equal(result.units.length, 1)
  assert.equal(result.units[0].useQuantity, null)
  assert.equal(result.stats.alerts, 0)
})

test('相同货号和条码不跨货主、规格或单位合并，正品可用不再扣锁定', () => {
  const rows = [
    item('1','1',8,{currentQuantity: 10, lockedQuantity: 2}),
    item('1','2',3,{currentQuantity: 5, lockedQuantity: 2}),
    item('1','3',7,{unitName:'箱'}),
    item('1','1',1,{ownerId:'02'}),
    item('2','1',6)
  ]
  const result = stockSummary(rows)
  assert.equal(result.groups.length, 4)
  assert.equal(result.units.length, 2)
  assert.equal(result.units.find(u => u.unitName === '个').useQuantity, 18)
  assert.equal(result.units.find(u => u.unitName === '箱').useQuantity, 7)
  const g = result.groups.find(g => g.warehouseCount === 2)
  assert.deepEqual([g.currentQuantity,g.lockedQuantity,g.useQuantity,g.status], [15,4,11,'normal'])
})

test('全零与信息不足的零可用单列，仅现存或锁定有量且零可用才算预警', () => {
  const rows = [
    item('1','1',0,{currentQuantity:0,lockedQuantity:0}),
    item('2','1',0,{currentQuantity:0}),
    item('3','1',0,{currentQuantity:2}),
    item('4','1',0,{lockedQuantity:7}),
    item('5','1',null,{currentQuantity:15}),
    item('6','1',0,{currentQuantity:-1}),
    item('7','1',0,{currentQuantity:1}),
    item('7','2',20)
  ]
  const {groups,stats,units} = stockSummary(rows)
  assert.deepEqual(stats,{total:7, alerts:3, negative:1, unknown:1, out:2, low:0, normal:1, empty:2, positive:1})
  assert.deepEqual(groups.map(g => g.status), ['negative','unknown','out','out','normal','empty','empty'])
  assert.notEqual(groups[5].reason, groups[6].reason)
  assert.equal(units[0].useQuantity,null)
})

test('预警值按单规格合并可用量含上限，0 关闭低可用，非法输入回到默认值', () => {
  const rows = [item('1','1',6),item('1','2',4),item('2','1',11),item('3','1',-1)]
  for (const threshold of [undefined,null,'','abc',-1,1.5,1000000000]) {
    assert.equal(stockSummary(rows,threshold).stats.low,1)
  }
  assert.equal(stockSummary(rows,'11').stats.low,2)
  assert.equal(stockSummary(rows,9).stats.low,0)
  assert.equal(stockSummary(rows,0).stats.alerts,1)
})

test('单位的已知小计只含分仓数据齐全的规格，分别统计各字段覆盖范围', () => {
  const rows = [
    item('1','1',4,{currentQuantity:5, lockedQuantity:1}),
    item('1','2',4,{currentQuantity:9}),
    item('2','1',6,{lockedQuantity:0}),
    item('3','1',8,{lockedQuantity:3}),
    item('4','1',0,{unitName:'组'})
  ]
  const result = stockSummary(rows)
  const [pieces,sets] = result.units
  assert.equal(pieces.useQuantity,22)
  assert.equal(pieces.currentQuantity,null)
  assert.equal(pieces.lockedQuantity,null)
  assert.deepEqual(pieces.partial,{lockedQuantity:{sum:3,missing:1},currentQuantity:{sum:14,missing:2}})
  assert.deepEqual(sets.partial.lockedQuantity,{sum:null,missing:1})
  const invalid = stockSummary([item('5','1',0,{currentQuantity:0,lockedQuantity:-1})])
  assert.equal(invalid.stats.unknown,1)
})

test('规格状态小计覆盖所有分页，分仓为负与正可用可交叉，按单位保留精度和缺报', () => {
  const rows=Array.from({length:41},(_,i)=>item(i,'1',1,{currentQuantity:'0.1',lockedQuantity:'0.02'}))
  rows.push(item('a','1',8),item('a','2',-1),item('b','3',-18),item('c','3',12,{unitName:'包'}))
  const {units,scoped}=stockSummary(rows,10,'positive')
  assert.equal(units[0].useQuantity,30)
  assert.equal(scoped.groups.length,43)
  assert.equal(scoped.groups[0].status,'negative')
  assert.equal(scoped.warehouses,3)
  assert.equal(scoped.totalRows,44)
  assert.equal(scoped.units[0].useQuantity,48)
  assert.deepEqual(scoped.units[0].partial,{currentQuantity:{missing:1,sum:'4.1'},lockedQuantity:{missing:1,sum:'0.82'}})
  assert.equal(scoped.units[1].useQuantity,12)
  const neg=stockSummary(rows,10,'negative').scoped
  assert.equal(neg.units[0].useQuantity,-11)
  assert.equal(neg.totalRows,3)
  assert.equal(neg.groups.length,2)
  assert.equal(stockSummary(rows,10,'alerts').scoped.groups.length,43)
  assert.deepEqual(stockSummary(rows,10,'unknown').scoped,{groups:[],units:[],warehouses:0,totalRows:0})
})
