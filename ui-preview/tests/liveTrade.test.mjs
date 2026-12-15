import test from 'node:test';
import assert from 'node:assert/strict';
import { stockView, orderUrl, orderRow } from '../src/liveTrade.js';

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
