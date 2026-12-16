import {test} from 'node:test'
import assert from 'node:assert/strict'
import {cents,selectedItem,groupChange,stockGap,conflicts,confirmGroupChange,boundMeasure} from '../src/groupChange.js'

const binding={ownerId:'1234',warehouseId:'5',skuId:'9007199254740993',quantityId:'11',unitName:'件'}
const stock={...binding,skuBarcode:'000123',warehouseName:'华东',goodsName:'已选商品',skuName:'90 抽',useQuantity:8}
const data={jackyun:{kind:'inventory',rows:[stock]}}
const choice=selectedItem(data,stock)
const form={code:' G01 ',name:'新团',client:'客户',brand:'品牌',ar_node:'已发货',ap_node:'已签收',mechanism:'免邮',
  starts_at:'2026-12-17T00:00',ends_at:'2026-12-18T23:59:59',with_item:true,kind:'代发',retail:'',supply:'0.29',cost:'4.5',
  sku:choice.sku,warehouse:choice.warehouse,item_name:choice.item_name}
const created=groupChange('groups',form,choice)
const saved={...created.body,ar_node:1,ap_node:2,items:[{...created.body.items[0],owner:'品牌'}]}

test('开团金额按分解析，空标价与零元不同，拒绝越界、科学计数与小数超过两位',()=>{
  assert.equal(cents('0.29','标价'),29)
  assert.equal(cents('1000000.00','标价'),100000000)
  assert.equal(cents('','标价',true),null)
  assert.equal(cents('0','标价',true),0)
  for(const bad of ['1e2','1.001','1000000.01','-1','',NaN])assert.throws(()=>cents(bad,'标价'))
})

test('新建不带首件不提交残余商品，改期只写起止时间，添加仅写对应商品',()=>{
  const payload=groupChange('groups',{...form,with_item:false},choice)
  assert.deepEqual(payload.body.items,[])
  assert.equal(payload.body.code,'G01')
  assert.deepEqual(groupChange('window',form).body,{
    group_code:'G01',starts_at:'2026-12-17T00:00:00',ends_at:'2026-12-18T23:59:59'
  })
  assert.deepEqual(groupChange('items',form,choice).body,{group_code:'G01',sku:'000123',warehouse:'华东',name:'已选商品 90 抽',
    kind:'代发',retail_cents:null,supply_cents:29,cost_cents:450,jackyun_binding:binding})
  assert.throws(()=>groupChange('window',{...form,ends_at:'2026-12-16T23:59'}),/截团/)
  assert.throws(()=>groupChange('items',{...form,item_name:'名'.repeat(121)}),/120/)
})

test('库存有歧义或修改绑定字段时不沿用原记录，手动商品不写绑定',()=>{
  assert.throws(()=>selectedItem({jackyun:{kind:'inventory',rows:[stock,{...stock,quantityId:'91'}]}},stock),/多行/)
  assert.throws(()=>selectedItem({jackyun:{kind:'inventory',rows:[{...stock,unitName:''}]}},stock),/单位/)
  assert.throws(()=>groupChange('items',{...form,warehouse:'另一仓'},choice),/变更/)
  assert.throws(()=>groupChange('items',{...form,sku:'新码'},choice),/变更/)
  assert.ok(!('jackyun_binding' in groupChange('items',form).body))
})

test('计划和已核实团商品按个显示，提交仍用原单位，历史绑定不确定时不推测',()=>{
  const row={...stock,unitName:'ml',displayUnit:'个',displaySpec:'10 ml',goodsName:'小样10ml',skuName:'默认规格'}
  const source={jackyun:{kind:'inventory',rows:[row]}}
  const selected=selectedItem(source,row)
  const item=groupChange('items',{...form,item_name:selected.item_name},selected).body
  assert.deepEqual(item.jackyun_binding,{...binding,unitName:'ml'})
  assert.equal(item.name,'小样 10 ml')
  assert.equal(stockGap('2',row),'预计余 6 个')
  assert.equal(stockGap('10',row),'缺 2 个')
  assert.equal(boundMeasure(source,item),'个 · 规格 10 ml')
  assert.equal(boundMeasure(null,item),'绑定原单位 ml')
  assert.equal(boundMeasure(source,{...item,sku:'旧条码'}),'绑定原单位 ml')
  for(const diff of [{skuBarcode:'999'},{ownerId:'8'},{quantityId:'99'},{unitName:'个'},{displaySpec:''}]){
    assert.equal(boundMeasure({jackyun:{kind:'inventory',rows:[{...row,...diff}]}},item),'绑定原单位 ml')
  }
})

test('同期计划仅提示同仓同货主同规格，已锁定不再扣减，空数或负数不算可承诺量',()=>{
  assert.equal(stockGap('10',{...stock,lockedQuantity:8}),'缺 2 件')
  assert.equal(stockGap('2',stock),'预计余 6 件')
  assert.match(stockGap('0',stock),/正整数/)
  for(const useQuantity of [null,'',-1,'NaN'])assert.match(stockGap('2',{...stock,useQuantity}),/核实/)
  const onDay=r=>conflicts([saved],r,'2026-12-18T00:00','2026-12-18T23:59')
  assert.deepEqual(onDay(stock),[saved])
  assert.deepEqual(onDay({...stock,warehouseId:'999'}),[])
  assert.deepEqual(conflicts([saved],stock,'2026-12-19T00:00','2026-12-19T23:59'),[])
})

test('写后回读按团号、时间、结算节点、价格和稳定库存标识逐项复核',()=>{
  assert.equal(confirmGroupChange(saved,created),true)
  assert.equal(confirmGroupChange({...saved,ar_node:2},created),false)
  assert.equal(confirmGroupChange({...saved,ends_at:'2026-12-18T23:59'},created),false)
  for(const alter of [{cost_cents:500},{jackyun_binding:{...binding,quantityId:'999'}},{warehouse:'其他仓'}]){
    assert.equal(confirmGroupChange({...saved,items:[{...saved.items[0],...alter}]},created),false)
  }
  assert.equal(confirmGroupChange(saved,groupChange('window',form)),true)
  assert.equal(confirmGroupChange(saved,groupChange('items',form,choice)),true)
})
