import test from "node:test";
import assert from "node:assert/strict";
import {ledgerRows, salesReference} from "../src/ledger.js";

const orders = [
  {clientId: "cid_a", no: "SO-101", sku: "SKU-A1", name: "精密轴承", company: "华盛贸易", date: "2026-04-01", status: "done"},
  {clientId: "cid_b", no: "SO-102", sku: "SKU-B2", name: "工业胶带", company: "华盛贸易", date: "2026-04-10", status: "done"},
  {clientId: "cid_a", no: "SO-103", sku: "SKU-C3", name: "不锈钢螺丝", company: "华盛贸易", date: "2026-04-15", status: "cancelled"},
  {clientId: "cid_a", no: "SO-104", sku: "SKU-D4", name: "密封圈", company: "华盛贸易", date: "2026-03-31", status: "done"},
  {clientId: "cid_a", no: "SO-105", sku: "SKU-E5", name: "齿轮箱", company: "华盛贸易", date: "2026-04-16", status: "done"},
  {clientId: "cid_a", no: "SO-106", sku: "SKU-F6", name: "无效日订单", company: "华盛贸易", date: "2026-04-31", status: "done"},
  {clientId: "cid_a", no: "SO-107", sku: "SKU-G7", name: "非标准日", company: "华盛贸易", date: "2026-4-05", status: "done"},
  {clientId: "cid_c", no: "SO-108", sku: "SKU-H8", name: "电机总成", company: "北辰科技", date: "2026-04-08", status: "open"}
];

test("同名不同ID仅按clientId匹配且包含当月首日至截止日及取消状态", () => {
  const res = salesReference(orders, [{clientId: "cid_a"}], "2026-04-15");
  assert.deepEqual(res.map(o => o.no), ["SO-101", "SO-103"]);
  assert.deepEqual(
    salesReference(orders, [{clientId: "cid_a"}], "2026-04-01").map(o => o.no),
    ["SO-101"]
  );
});

test("多行重复ID与应付无ID行混合时去重保序且无副作用", () => {
  const rows = [{clientId: "cid_c"}, {}, {clientId: "  "}, {clientId: "cid_a"}, {clientId: "cid_c"}];
  const beforeOrders = structuredClone(orders);
  const beforeRows = structuredClone(rows);
  const res = salesReference(orders, rows, "2026-04-15");
  assert.deepEqual(res.map(o => o.no), ["SO-101", "SO-103", "SO-108"]);
  assert.deepEqual(orders, beforeOrders);
  assert.deepEqual(rows, beforeRows);
});

test("空数据或无有效客户ID与无效日期绝不退回全量", () => {
  assert.deepEqual(salesReference(orders, [], "2026-04-15"), []);
  assert.deepEqual(salesReference(orders, [{}, {clientId: ""}, {clientId: "   "}, {clientId: null}], "2026-04-15"), []);
  assert.deepEqual(salesReference([], [{clientId: "cid_a"}], "2026-04-15"), []);
  for (const badDay of ["", "2026-02-30", "2026-4-15", "2026-04-15T00:00:00Z", "2026-04-15 ", null]) {
    assert.deepEqual(salesReference(orders, [{clientId: "cid_a"}], badDay), []);
  }
});

test("lookup忽略首尾空格和大小写模糊过滤单号货号商品名客户名", () => {
  const rows = [{clientId: "cid_a"}, {clientId: "cid_c"}];
  assert.deepEqual(salesReference(orders, rows, "2026-04-15", "  so-103  ").map(o => o.no), ["SO-103"]);
  assert.deepEqual(salesReference(orders, rows, "2026-04-15", " sku-a1 ").map(o => o.no), ["SO-101"]);
  assert.deepEqual(salesReference(orders, rows, "2026-04-15", " 电机 ").map(o => o.no), ["SO-108"]);
  assert.deepEqual(salesReference(orders, rows, "2026-04-15", " 北辰 ").map(o => o.no), ["SO-108"]);
  assert.deepEqual(salesReference(orders, rows, "2026-04-15", "   ").map(o => o.no), ["SO-101", "SO-103", "SO-108"]);
  assert.deepEqual(salesReference(orders, rows, "2026-04-15", "无匹配"), []);
});

test("客户应收只携带匹配的客户 ID，品牌应付不关联销售", () => {
  const rows = ledgerRows("receive", "2026-12-14");
  const byClient = source => [...new Set(source.map(row => row.clientId))];
  assert.deepEqual(byClient(rows), ["c1", "c2", "c3"]);
  assert.deepEqual(byClient(rows.filter(row => row.state === "已结清")), ["c2", "c3"]);
  assert.deepEqual(byClient(rows.filter(row => row.state === "已逾期")), ["c1"]);
  assert.deepEqual(byClient(ledgerRows("pay", "2026-12-14")), [null]);
});
