import {useMemo} from 'react'
import {testWarehouse} from './liveTrade.js'
import {stockSummary} from './stockSummary.js'
import { IconBox, IconShoppingBag } from '@tabler/icons-react';
import { Metric } from './LiveOverview.jsx';
import { useRead } from './liveApi.js';

function isNonNegativeInt(value) {
  return typeof value === 'number' && Number.isInteger(value) && Number.isFinite(value) && value >= 0;
}

function formatInt(value) {
  return value.toLocaleString('zh-CN');
}

function normalizeDay(day) {
  if (typeof day !== 'string') return '';
  const trimmed = day.trim();
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(trimmed);
  if (!match) return '';
  const year = Number(match[1]);
  const month = Number(match[2]);
  const date = Number(match[3]);
  const utc = new Date(Date.UTC(year, month - 1, date));
  if (
    utc.getUTCFullYear() !== year ||
    utc.getUTCMonth() !== month - 1 ||
    utc.getUTCDate() !== date
  ) {
    return '';
  }
  return trimmed;
}

function shortDate(value) {
  if (typeof value !== 'string') return '';
  const match = /\d{4}-(\d{2}-\d{2})/.exec(value);
  return match ? match[1] : '';
}

function shortDateTime(value) {
  if (typeof value !== 'string') return '';
  const match = /\d{4}-(\d{2}-\d{2})[T\s](\d{2}:\d{2})/.exec(value);
  return match ? `${match[1]} ${match[2]}` : shortDate(value);
}

function retryNote(errorText) {
  const clean = errorText.replace(/，请(?:稍后)?重试$/, '');
  return `${clean}，点击重试`;
}

function stockMetric(data, threshold) {
  if (!data || data.report_error || data.jackyun?.kind !== 'inventory' || !Array.isArray(data.jackyun.rows)) return null
  const {rows, end, hot_check} = data.jackyun
  if (rows.some(row=>!row || typeof row !== 'object')) return null
  const {stats} = stockSummary(rows, threshold)
  const stamp = Date.parse(String(end || '').replace(' ', 'T') + '+08:00')
  const age = Date.now() - stamp
  const notes = [shortDateTime(end) && `快照 ${shortDateTime(end)}`, stats.unknown && `待核 ${formatInt(stats.unknown)} 个`]
  const test = rows.filter(r => testWarehouse(r) && r?.useQuantity > 0).length
  if (test) notes.push(`${formatInt(test)} 条可用记录疑似测试仓`)
  if (!Number.isFinite(age) || age < 0 || age > 4 * 3600000) notes.push('时间待核')
  else if (hot_check?.state !== 'complete') notes.push('锁定量待核')
  return {value:formatInt(stats.total) + ' 个规格', alerts:stats.alerts, note:notes.filter(Boolean).join(' · '),
    quantityAlerts:stats.deficit+stats.out+stats.low, warehouseAlerts:stats.negative}
}

export function LiveIndicators({ day, go, inventory }) {
  const validDay = normalizeDay(day);
  const ordersPath = validDay
    ? `/api/trade/orders?source=jackyun&until=${validDay}`
    : '';

  const orders = useRead(ordersPath);
  const stock = useMemo(() => stockMetric(inventory.data, inventory.threshold), [inventory.data, inventory.threshold])

  const openOrders = () => {
    if (typeof go === 'function') {
      go({ page: 'trade', view: 'orders', q: '' });
    }
  };

  const openStock = (status) => {
    if (typeof go === 'function') {
      go({ page: 'trade', view: 'stock', q: '', status });
    }
  };

  let orderValue = '—';
  let orderNote = '仅覆盖修改窗口去重订单';
  let orderClick = openOrders;

  if (!validDay) {
    orderNote = '日期无效 · 仅覆盖修改窗口订单';
  } else if (orders.loading) {
    orderNote = '加载中 · 仅覆盖修改窗口订单';
  } else if (orders.error) {
    orderNote = retryNote(orders.error);
    orderClick = orders.retry;
  } else if (
    orders.data &&
    (orders.data.state === 'ready' || orders.data.state === 'stale') &&
    isNonNegativeInt(orders.data.order_count)
  ) {
    orderValue = `${formatInt(orders.data.order_count)} 单`;
    const startText = shortDate(orders.data.start);
    const endText = shortDate(orders.data.end);
    const windowText = startText && endText ? `${startText}~${endText}` : '';
    const hasTotal = isNonNegativeInt(orders.data.total);

    if (orders.data.state === 'stale') {
      orderNote = windowText
        ? `修改于 ${windowText}，数据较旧`
        : '仅覆盖修改窗口，数据较旧';
    } else if (windowText && hasTotal) {
      orderNote = `修改于 ${windowText}，${formatInt(orders.data.total)} 行`;
    } else if (windowText) {
      orderNote = `仅覆盖修改窗口${windowText}`;
    } else if (hasTotal) {
      orderNote = `仅覆盖修改窗口，含${formatInt(orders.data.total)}明细行`;
    } else {
      orderNote = '仅覆盖修改窗口去重订单';
    }
  } else {
    orderNote = '暂不可用 · 仅覆盖修改窗口订单';
  }

  const stockNote = inventory.loading ? '正在读取库存' : inventory.error ? retryNote(inventory.error)
    : stock?.note || '未取得完整库存，查看详情'

  return (
    <>
      <Metric
        label="销售订单"
        icon={IconShoppingBag}
        tone="sand"
        value={orderValue}
        note={validDay ? `下单截至 ${validDay} · ${orderNote}` : orderNote}
        onClick={orderClick}
      />
      <div className="stock-card" role="group" aria-label="库存概况">
        <Metric
          label="库存总表"
          icon={IconBox}
          tone="purple"
          value={stock?.value || '—'}
          note={stockNote}
          onClick={inventory.error ? inventory.retry : ()=>openStock('total')}
        />
        {stock && <button type="button" className="stock-alert-link" onClick={()=>openStock('alerts')}>
          库存预警 {formatInt(stock.alerts)} 个{stock.alerts<stock.quantityAlerts+stock.warehouseAlerts && '（去重）'} <span aria-hidden="true">→</span>
          <span className="stock-alert-counts">总量预警 {formatInt(stock.quantityAlerts)} · 分仓异常 {formatInt(stock.warehouseAlerts)}</span>
        </button>}
      </div>
    </>
  );
}

export default LiveIndicators;
