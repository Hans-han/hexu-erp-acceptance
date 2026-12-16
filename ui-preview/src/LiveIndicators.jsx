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

function shortStatus(state) {
  if (typeof state !== 'string') return '';
  const trimmed = state.trim();
  if (!trimmed || trimmed.length > 8) return '';
  return trimmed;
}

function stockBreakdown(source, fallback) {
  if (!source || typeof source !== "object" || Array.isArray(source)) {
    return fallback;
  }

  const {
    positive_rows: pos,
    negative_rows: neg,
    zero_rows: zero,
    test_positive_rows: testPos,
    count,
    state,
  } = source;

  const isNonNegSafeInt = (v) => Number.isSafeInteger(v) && v >= 0;
  if (
    !isNonNegSafeInt(pos) ||
    !isNonNegSafeInt(neg) ||
    !isNonNegSafeInt(zero) ||
    !isNonNegSafeInt(testPos) ||
    !isNonNegSafeInt(count)
  ) {
    return fallback;
  }

  if (testPos > pos || pos > count || neg > count - pos || zero !== count - pos - neg) {
    return fallback;
  }

  const base =
    testPos > 0
      ? `可用为正 ${pos} 行 · 其中 ${testPos} 行仓名含测试`
      : `可用为正 ${pos} 行`;

  return state === "更新延迟" ? `更新延迟 · ${base}` : base;
}

export function LiveIndicators({ day, go }) {
  const validDay = normalizeDay(day);
  const ordersPath = validDay
    ? `/api/trade/orders?source=jackyun&until=${validDay}`
    : '';

  const orders = useRead(ordersPath);
  const integrations = useRead('/api/integrations');

  const openOrders = () => {
    if (typeof go === 'function') {
      go({ page: 'trade', view: 'orders', q: '' });
    }
  };

  const openStock = () => {
    if (typeof go === 'function') {
      go({ page: 'trade', view: 'stock', q: '' });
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

  const liveSources = Array.isArray(integrations.data?.live_sources)
    ? integrations.data.live_sources
    : [];
  const stockSource =
    liveSources.find((item) => item && typeof item === 'object' && item.channel === 'stock') ||
    null;

  let stockValue = '—';
  let stockNote = '按仓库和规格统计';
  let stockClick = openStock;

  if (integrations.loading) {
    stockNote = '加载中 · 按仓库和规格统计';
  } else if (integrations.error) {
    stockNote = retryNote(integrations.error);
    stockClick = integrations.retry;
  } else if (stockSource && (stockSource.ok === true || typeof stockSource.state==='string' && stockSource.state.includes('锁定量')) && isNonNegativeInt(stockSource.count)) {
    stockValue = `${formatInt(stockSource.count)} 行`;
    const statusText = shortStatus(stockSource.state);
    const asOfText = shortDateTime(stockSource.as_of);

    if (statusText) {
      stockNote = [statusText,asOfText].filter(Boolean).join(" · ");
    } else if (asOfText) {
      stockNote = `按仓库和规格统计(${asOfText})`;
    } else {
      stockNote = '按仓库和规格统计';
    }
    const split = stockBreakdown(stockSource, '');
    if (split) stockNote = [split, asOfText].filter(Boolean).join(' · ');
    if (!stockSource.ok) stockNote = [stockSource.state,asOfText].filter(Boolean).join(' · ');
  } else {
    const statusText = shortStatus(stockSource?.state);
    stockNote = statusText
      ? `${statusText} · 按仓库和规格统计`
      : '暂不可用 · 按仓库和规格统计';
  }

  return (
    <>
      <Metric
        label="销售订单"
        icon={IconShoppingBag}
        tone="sand"
        value={orderValue}
        note={orderNote}
        onClick={orderClick}
      />
      <Metric
        label="分仓库存"
        icon={IconBox}
        tone="purple"
        value={stockValue}
        note={stockNote}
        onClick={stockClick}
      />
    </>
  );
}

export default LiveIndicators;
