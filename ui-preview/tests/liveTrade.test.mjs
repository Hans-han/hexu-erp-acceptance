import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveGroupStock, hotCheckText, stockRowCheck, stockView, orderUrl, orderRow, amountExplanation } from '../src/liveTrade.js';

test('stockView returns unavailable when jackyun inventory is missing or invalid', () => {
  assert.deepEqual(stockView(null), { state: 'unavailable', rows: [], warehouses: [], total: null });
  assert.deepEqual(stockView({}), { state: 'unavailable', rows: [], warehouses: [], total: null });
  assert.deepEqual(stockView({ jackyun: { kind: 'orders', rows: [] } }), {
    state: 'unavailable',
    rows: [],
    warehouses: [],
    total: null,
  });
});

test('stockView returns error when report_error is present', () => {
  const res = stockView({
    report_error: 'sync failed',
    jackyun: { kind: 'inventory', observed_at: '2026-12-15T10:00:00Z', rows: [] },
  });
  assert.deepEqual(res, { state: 'error', rows: [], warehouses: [], total: null });
});

test('stockView preserves duplicate barcodes across warehouses without summing and keeps full warehouse list', () => {
  const rowA = {
    quantityId: 'q1',
    ownerId: 'o1',
    ownerName: '自营',
    warehouseId: 'w1',
    warehouseName: '杭州仓',
    warehouseCode: 'HZ01',
    skuId: 's1',
    skuBarcode: '6900001',
    goodsNo: 'G-01',
    goodsName: '保温杯',
    skuName: '500ml',
    unitName: '个',
    useQuantity: 12,
    currentQuantity: '12.0',
  };
  const rowB = {
    ...rowA,
    quantityId: 'q2',
    ownerId: 'o2',
    ownerName: '代销',
    warehouseId: 'w2',
    warehouseName: '上海仓',
    warehouseCode: 'SH01',
    useQuantity: 8,
    currentQuantity: '8.5',
  };
  const data = { jackyun: { kind: 'inventory', observed_at: '2026-12-15', rows: [rowA, rowB] } };

  const all = stockView(data);
  assert.equal(all.state, 'ready');
  assert.equal(all.total, 2);
  assert.equal(all.rows.length, 2);
  assert.equal(all.rows[0], rowA);
  assert.equal(all.rows[1], rowB);
  assert.deepEqual(all.warehouses, [
    { id: 'w1', name: '杭州仓' },
    { id: 'w2', name: '上海仓' },
  ]);

  const onlyW2 = stockView(data, '', 'w2');
  assert.equal(onlyW2.total, 2);
  assert.equal(onlyW2.rows.length, 1);
  assert.equal(onlyW2.rows[0], rowB);
  assert.equal(onlyW2.warehouses.length, 2);
});

test('stockView handles zero, negative, and null useQuantity with shortOnly filtering', () => {
  const rows = [
    { quantityId: '1', warehouseId: 'w1', warehouseName: '主仓', goodsName: '甲', useQuantity: 5 },
    { quantityId: '2', warehouseId: 'w1', warehouseName: '主仓', goodsName: '乙', useQuantity: 0 },
    { quantityId: '3', warehouseId: 'w1', warehouseName: '主仓', goodsName: '丙', useQuantity: -4 },
    { quantityId: '4', warehouseId: 'w1', warehouseName: '主仓', goodsName: '丁', useQuantity: null },
  ];
  const data = { jackyun: { kind: 'inventory', rows } };

  const all = stockView(data, '', '', false);
  assert.equal(all.rows.length, 4);
  assert.equal(all.short, 2);
  assert.equal(all.missing, 1);

  const shortOnly = stockView(data, '', '', true);
  assert.deepEqual(
    shortOnly.rows.map((r) => r.quantityId),
    ['2', '3']
  );
  assert.equal(shortOnly.short, 2);
  assert.equal(shortOnly.missing, 0);
  assert.equal(shortOnly.total, 4);
});

test('stockView search ignores whitespace and case across item, warehouse, spec, code, barcode, and skuId', () => {
  const rows = [
    {
      quantityId: '1',
      warehouseId: 'w1',
      warehouseName: '华东 一仓',
      warehouseCode: 'HD-01',
      skuId: 'SKU_99A',
      skuBarcode: '00690123',
      goodsNo: 'GN-2026',
      goodsName: '有机绿茶',
      skuName: '礼盒 装',
      useQuantity: 3,
    },
  ];
  const data = { jackyun: { kind: 'inventory', rows } };

  assert.equal(stockView(data, '  gn-2026 ').rows.length, 1);
  assert.equal(stockView(data, '华东一仓').rows.length, 1);
  assert.equal(stockView(data, '礼 盒装').rows.length, 1);
  assert.equal(stockView(data, 'sku_99a').rows.length, 1);
  assert.equal(stockView(data, '00690123').rows.length, 1);
  assert.equal(stockView(data, '不存在').rows.length, 0);
});

test('orderUrl encodes query, trims and truncates to 100 chars, clamps offset, and validates until', () => {
  const longQ = `  ${'A&='.repeat(40)}  `;
  const url = orderUrl(longQ, 30, '2026-12-15');
  const parsed = new URL(url, 'http://localhost');
  assert.equal(parsed.pathname, '/api/trade/orders');
  assert.equal(parsed.searchParams.get('source'), 'jackyun');
  assert.equal(parsed.searchParams.get('q').length, 100);
  assert.equal(parsed.searchParams.get('offset'), '30');
  assert.equal(parsed.searchParams.get('until'), '2026-12-15');

  const fallback = orderUrl('茶&杯', -5, '2026/12/15');
  assert.equal(fallback, '/api/trade/orders?source=jackyun&q=%E8%8C%B6%26%E6%9D%AF&offset=0');
});

test('orderRow whitelists fields, strips privacy data, preserves string ids, and validates qty and amount_cents', () => {
  const sanitized = orderRow({
    order_no: '00098765',
    sku: '0069012345',
    goods_name: '保温杯',
    ordered_at: '2026-12-15 09:00:00',
    status: '已发货',
    qty: 2,
    amount_cents: 0,
    buyer_name: 'PRIVATE',
    mobile: 'PRIVATE',
    address: 'PRIVATE',
  });
  assert.deepEqual(sanitized, {
    order_no: '00098765',
    sku: '0069012345',
    goods_name: '保温杯',
    ordered_at: '2026-12-15 09:00:00',
    status: '已发货',
    qty: 2,
    amount_cents: 0,
    sale_cents: null,
    allocated_cents: null,
    gift: null,
  });
  assert.equal('buyer_name' in sanitized, false);
  assert.equal('mobile' in sanitized, false);
  assert.equal('address' in sanitized, false);

  const invalidNums = orderRow({ order_no: 'SO1', sku: 'S1', qty: 0, amount_cents: -1 });
  assert.equal(invalidNums.qty, null);
  assert.equal(invalidNums.amount_cents, null);

  const floatNums = orderRow({ qty: 1.5, amount_cents: 99.5 });
  assert.equal(floatNums.qty, null);
  assert.equal(floatNums.amount_cents, null);
});

test('legacy change reports remain partial and full-width barcode queries keep leading zeros', () => {
  const data={jackyun:{rows:[{warehouseCode:'A',goodsNo:'LT1',skuBarcode:'000123',useQuantity:2}]}}
  const result=stockView(data,'０００１２３','A')
  assert.equal(result.partial,true)
  assert.equal(result.total,1)
  assert.equal(result.rows[0].skuBarcode,'000123')
})


test('sale, allocated, terminal and gift status remain independent',()=>{
  const r=orderRow({sale_cents:1320,allocated_cents:995,amount_cents:0, gift:0})
  assert.deepEqual([r.sale_cents,r.allocated_cents,r.amount_cents,r.gift],[1320,995,0,0])
  assert.match(amountExplanation(r),/口径不同/)
  assert.match(amountExplanation({sale_cents:0,gift:1}),/赠品/)
  assert.match(amountExplanation({sale_cents:0,gift:true}),/原因未确认/)
  assert.match(amountExplanation({amount_cents:750}),/暂缺/)
  const unsupported=orderRow({sale_cents:'0',allocated_cents:-3,gift:'1'})
  assert.deepEqual([unsupported.sale_cents,unsupported.allocated_cents,unsupported.gift],[null,null,null])
})

test('stock scope counts reflect the warehouse and term, with available separate from current and locked', () => {
  const rows=[
    {warehouseId:'1',goodsName:'霜',useQuantity:6,currentQuantity:'8.00',lockedQuantity:2},
    {warehouseId:'1',goodsName:'霜',useQuantity:0,currentQuantity:'0.25',lockedQuantity:0},
    {warehouseId:'1',goodsName:'霜',useQuantity:-4,currentQuantity:0,lockedQuantity:4},
    {warehouseId:'1',goodsName:'霜',useQuantity:null,currentQuantity:null},
    {warehouseId:'2',goodsName:'霜',useQuantity:9,currentQuantity:10},
    {warehouseId:'1',goodsName:'其他',useQuantity:5,currentQuantity:5}
  ];
  const view=mode=>stockView({jackyun:{kind:'inventory',rows}},'霜','1',mode);
  const expected={positive:1,zero:1,negative:1,unknown:1,currentPositive:2,currentMissing:1};
  for (const [mode,indexes] of Object.entries({all:[0,1,2,3],positive:[0],zero:[1],negative:[2],unknown:[3],current:[0,1],short:[1,2]})) {
    assert.deepEqual(view(mode).stats,expected);
    assert.deepEqual(view(mode).rows,indexes.map(i=>rows[i]));
  }
  assert.equal(view('positive').rows[0].useQuantity,6);
  assert.equal(view('negative').rows[0].lockedQuantity,4);
});

test('test-looking warehouse names stay visible by default, optional exclusion checks the name only',()=>{
  const rows=[
    {warehouseId:'1',warehouseName:'甲测试仓',useQuantity:1},
    {warehouseId:'1',warehouseName:'甲测试仓',useQuantity:0},
    {warehouseId:'2',warehouseName:'乙仓',goodsName:'测试商品',useQuantity:2},
    {warehouseId:'3',warehouseName:'丙仓',useQuantity:-2}
  ];
  const data={jackyun:{kind:'inventory',rows}};
  const all=stockView(data);
  assert.equal(all.testRows,2);
  assert.equal(all.testPositive,1);
  assert.equal(all.stats.positive,2);
  assert.equal(all.rows.length,4);
  const filtered=stockView(data,'','','positive',true);
  assert.deepEqual(filtered.rows,[rows[2]]);
  assert.equal(filtered.stats.positive,1);
  assert.equal(filtered.stats.negative,1);
  assert.equal(filtered.testPositive,1);
  assert.equal(stockView(data,'','2').testRows,0);
  assert.equal(stockView(data).rows.length,4);
});

test('bound lookup checks all inventory identity fields, including repeated IDs and units',()=>{
  const b={ownerId:'1',warehouseId:'2',skuId:'03',quantityId:'100000000000000000000001',unitName:'件'}
  const row={...b,skuBarcode:'NEW',useQuantity:4}
  const get=(rows,binding=b,top={})=>resolveGroupStock({jackyun:{kind:'inventory',rows},...top},{sku:'OLD',jackyun_binding:binding})
  assert.equal(get([row]).row,row)
  assert.match(get([row]).warning,/条码已变化/)
  for(const k of Object.keys(b)){
    assert.equal(get([row],{...b,[k]:''}).row,null)
    assert.equal(get([{...row,[k]:'9'}]).row,null)
  }
  assert.equal(get([row,{...row,skuId:'04'}]).row,null)
  assert.equal(get([row,{...row,quantityId:'10'}]).row,null)
  assert.equal(get([row],{...b,quantityId:Number(b.quantityId)}).row,null)
  assert.equal(get([row],null).row,null)
  assert.equal(get([row],b,{report_error:true}).row,null)
  assert.equal(get([row],b,{jackyun:{rows:[row]}}).row,null)
})
test('lock coverage is independent of the snapshot timestamp and scoped per inventory row',()=>{
  const report={hot_check:{state:'partial',attempted_at:'2026-12-15 10:32:00',total_barcodes:76,checked_barcodes:75,
    verified_ids:['1'],last_verified_at:{'2':'2026-12-15 08:32:00'}}}
  assert.match(hotCheckText(report),/部分复核.*75\/76.*10:32:00/)
  assert.match(hotCheckText({}),/未提供/)
  assert.match(stockRowCheck(report,{quantityId:'1'}),/本轮已核实/)
  assert.match(stockRowCheck(report,{quantityId:'2'}),/未核实.*08:32:00/)
})

test('exact stock code keeps similarly prefixed goods out of the sum unless requested',()=>{
  const rows=[
    {warehouseId:'1',goodsNo:'ABC-1',skuBarcode:'003',useQuantity:7},
    {warehouseId:'2',goodsNo:'ABC-1',skuBarcode:'003',useQuantity:-3},
    {warehouseId:'3',goodsNo:'ABC-10',skuBarcode:'0034',warehouseCode:'Test-wh',useQuantity:-10}
  ]
  const data={jackyun:{kind:'inventory',rows}}
  for(const q of ['ABC-1','003','００３']){
    assert.deepEqual(stockView(data,q).rows,rows.slice(0,2))
    assert.equal(stockView(data,q,'3').rows.length,0)
    assert.deepEqual(stockView(data,q,'','all',false,true).rows,rows)
  }
  assert.equal(stockView(data,'ABC').rows.length,3)
  assert.equal(stockView(data,'ABC','','all',true).rows.length,2)
})
