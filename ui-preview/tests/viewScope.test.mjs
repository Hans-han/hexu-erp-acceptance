// ui-preview/tests/viewScope.test.mjs

import test from 'node:test';
import assert from 'node:assert/strict';
import { adTarget, nextScope, validPeriodLengths } from '../src/viewScope.js';

test('adTarget prioritizes current ads route on browser back and strips display fields', () => {
  const last = { page: 'ads', client: 'client-b', account: 'acc-2', view: 'rebate', scroll: 10 };
  const backRoute = {
    page: 'ads',
    client: 'client-a',
    account: 'acc-1',
    view: 'month',
    scroll: 240,
    origin: 'history',
  };

  assert.deepEqual(adTarget(backRoute, last), {
    page: 'ads',
    client: 'client-a',
    account: 'acc-1',
    view: 'month',
  });

  const minimalBack = { page: 'ads', client: 'client-a', origin: 'popstate' };
  assert.deepEqual(adTarget(minimalBack, last), {
    page: 'ads',
    client: 'client-a',
    account: '',
    view: 'daily',
  });
});

test('adTarget falls back to last when route is not an ads client and returns null if none', () => {
  const last = {
    page: 'ads',
    client: 'client-b',
    account: 'acc-2',
    view: 'rebate',
    scroll: 88,
    origin: 'sidebar',
  };

  assert.deepEqual(adTarget({ page: 'overview' }, last), {
    page: 'ads',
    client: 'client-b',
    account: 'acc-2',
    view: 'rebate',
  });

  assert.deepEqual(adTarget({ page: 'ads' }, { page: 'ads', client: 'client-b' }), {
    page: 'ads',
    client: 'client-b',
    account: '',
    view: 'daily',
  });

  assert.equal(adTarget({ page: 'overview' }, null), null);
  assert.equal(adTarget({ page: 'ads', client: '' }, { page: 'ads', client: '   ' }), null);
});

test('single account and client aggregate are distinct and never inherit previous account', () => {
  const range = { days: 7, refDays: 7 };
  const singleCtx = {
    route: { page: 'ads', client: 'c1', account: 'a1', view: 'daily' },
    day: '2026-05-10',
    range,
    last: null,
  };

  assert.deepEqual(
    adTarget({ page: 'ads', client: 'c1', view: 'daily' }, singleCtx.route),
    { page: 'ads', client: 'c1', account: '', view: 'daily' },
  );

  const toAggregate = nextScope(singleCtx, { page: 'ads', client: 'c1', view: 'daily' });
  assert.equal(toAggregate.range, null);
  assert.deepEqual(toAggregate.last, { page: 'ads', client: 'c1', account: '', view: 'daily' });

  const aggregateWithRange = { ...toAggregate, range };
  const aggregateSwitchView = nextScope(aggregateWithRange, {
    page: 'ads',
    client: 'c1',
    account: '',
    view: 'month',
  });
  assert.deepEqual(aggregateSwitchView.range, range);

  const toSingle = nextScope(aggregateWithRange, {
    page: 'ads',
    client: 'c1',
    account: 'a1',
    view: 'daily',
  });
  assert.equal(toSingle.range, null);

  const toOtherAccount = nextScope(singleCtx, {
    page: 'ads',
    client: 'c1',
    account: 'a2',
    view: 'daily',
  });
  assert.equal(toOtherAccount.range, null);
  assert.deepEqual(toOtherAccount.last, { page: 'ads', client: 'c1', account: 'a2', view: 'daily' });
});

test('nextScope clears range when switching to a different client', () => {
  const ctx = {
    route: { page: 'ads', client: 'c1', account: 'a1', view: 'daily' },
    day: '2026-05-10',
    range: { days: 14, refDays: 14 },
    last: null,
  };

  const next = nextScope(ctx, { page: 'ads', client: 'c2', account: 'a1', view: 'daily' });
  assert.equal(next.range, null);
  assert.equal(next.day, '2026-05-10');
  assert.deepEqual(next.last, { page: 'ads', client: 'c2', account: 'a1', view: 'daily' });
});

test('nextScope clears range on cutoff day change and inherits day when omitted', () => {
  const range = { days: 10, refDays: 10 };
  const ctx = {
    route: { page: 'ads', client: 'c1', account: 'a1', view: 'daily' },
    day: '2026-05-10',
    range,
    last: null,
  };

  const inheritedDay = nextScope(ctx, { page: 'ads', client: 'c1', account: 'a1', view: 'month' });
  assert.equal(inheritedDay.day, '2026-05-10');
  assert.deepEqual(inheritedDay.range, range);

  const changedDay = nextScope(
    ctx,
    { page: 'ads', client: 'c1', account: 'a1', view: 'daily' },
    '2026-05-11',
  );
  assert.equal(changedDay.day, '2026-05-11');
  assert.equal(changedDay.range, null);
});

test('nextScope retains the same trial across a round trip to finance and other workspaces', () => {
  const adsCtx = {
    route: { page: 'ads', client: 'c1', account: 'a1', view: 'month' },
    day: '2026-05-10',
    range: { days: 30, refDays: 30 },
    last: null,
  };

  const leftAds = nextScope(adsCtx, { page: 'finance', tab: 'summary' });
  assert.deepEqual(leftAds.range, adsCtx.range);
  assert.deepEqual(leftAds.route, { page: 'finance', tab: 'summary' });
  assert.deepEqual(leftAds.last, { page: 'ads', client: 'c1', account: 'a1', view: 'month' });

  const otherNonAds = nextScope(leftAds, { page: 'settings', section: 'billing' });
  assert.deepEqual(otherNonAds.range, adsCtx.range);
  assert.deepEqual(otherNonAds.last, { page: 'ads', client: 'c1', account: 'a1', view: 'month' });

  const enteredFromNonAds = nextScope(
    { ...leftAds, range: { days: 7, refDays: 7 } },
    { page: 'ads', client: 'c1', account: 'a1', view: 'month' },
  );
  assert.deepEqual(enteredFromNonAds.range, {days:7,refDays:7});
  assert.equal(nextScope(leftAds, {...adsCtx.route,account:'a2'}).range, null);
  assert.equal(nextScope(leftAds, {...adsCtx.route,client:'c2'}).range, null);
  assert.equal(nextScope(leftAds, adsCtx.route, '2026-05-11').range, null);
  assert.deepEqual(enteredFromNonAds.last, { page: 'ads', client: 'c1', account: 'a1', view: 'month' });
});

test('nextScope preserves range across daily/month/rebate tabs and clears on weekly rebatePeriod or other views', () => {
  const range = { days: 15, refDays: 15 };
  const ctx = {
    route: { page: 'ads', client: 'c1', account: 'a1', view: 'daily' },
    day: '2026-05-10',
    range,
    last: null,
  };

  const toMonth = nextScope(ctx, { page: 'ads', client: 'c1', account: 'a1', view: 'month' });
  assert.deepEqual(toMonth.range, range);

  const toRebate = nextScope(toMonth, { page: 'ads', client: 'c1', account: 'a1', view: 'rebate' });
  assert.deepEqual(toRebate.range, range);

  const backToDaily = nextScope(toRebate, { page: 'ads', client: 'c1', account: 'a1', view: 'daily' });
  assert.deepEqual(backToDaily.range, range);

  const weeklyClick = nextScope(ctx, {
    page: 'ads',
    client: 'c1',
    account: 'a1',
    view: 'rebate',
    rebatePeriod: 'weekly',
    origin: 'kpi-7d',
    scroll: 120,
  });
  assert.equal(weeklyClick.range, null);
  assert.equal('rebatePeriod' in weeklyClick.route, false);
  assert.deepEqual(weeklyClick.route, {
    page: 'ads',
    client: 'c1',
    account: 'a1',
    view: 'rebate',
    origin: 'kpi-7d',
    scroll: 120,
  });

  const toOtherView = nextScope(ctx, { page: 'ads', client: 'c1', account: 'a1', view: 'audit' });
  assert.equal(toOtherView.range, null);
});

test('nextScope keeps input context and route immutable', () => {
  const prevRoute = Object.freeze({ page: 'ads', client: 'c1', account: 'a1', view: 'daily' });
  const prevRange = Object.freeze({ days: 7, refDays: 7 });
  const prevLast = Object.freeze({ page: 'ads', client: 'c0', account: '', view: 'month' });
  const ctx = Object.freeze({
    route: prevRoute,
    day: '2026-05-10',
    range: prevRange,
    last: prevLast,
  });
  const incomingRoute = Object.freeze({
    page: 'ads',
    client: 'c1',
    account: 'a1',
    view: 'rebate',
    rebatePeriod: 'weekly',
    extra: 'keep-me',
  });

  const next = nextScope(ctx, incomingRoute);
  assert.notEqual(next, ctx);
  assert.notEqual(next.route, incomingRoute);
  assert.equal(incomingRoute.rebatePeriod, 'weekly');
  assert.equal('rebatePeriod' in next.route, false);
  assert.equal(next.route.extra, 'keep-me');
  assert.equal(ctx.range, prevRange);
});

test('nextScope handles routes without a client and no previous last', () => {
  const ctx = {
    route: { page: 'home' },
    day: '2026-05-10',
    range: { days: 7, refDays: 7 },
    last: null,
  };

  const next = nextScope(ctx, { page: 'ads', view: 'daily', origin: 'menu' });
  assert.equal(next.range, null);
  assert.equal(next.last, null);
  assert.deepEqual(next.route, { page: 'ads', view: 'daily', origin: 'menu' });
});

test('validPeriodLengths validates 1..366 integers without implicit coercion', () => {
  assert.equal(validPeriodLengths(1, 1), true);
  assert.equal(validPeriodLengths(7, 14), true);
  assert.equal(validPeriodLengths(1, 366), true);
  assert.equal(validPeriodLengths(366, 366), true);

  assert.equal(validPeriodLengths(0, 7), false);
  assert.equal(validPeriodLengths(7, 0), false);
  assert.equal(validPeriodLengths(-3, 7), false);
  assert.equal(validPeriodLengths(367, 7), false);
  assert.equal(validPeriodLengths(7, 367), false);
  assert.equal(validPeriodLengths(7.5, 7), false);
  assert.equal(validPeriodLengths(7, 14.1), false);
  assert.equal(validPeriodLengths('7', 7), false);
  assert.equal(validPeriodLengths(7, '14'), false);
  assert.equal(validPeriodLengths(true, 7), false);
  assert.equal(validPeriodLengths(null, 7), false);
  assert.equal(validPeriodLengths(undefined, 7), false);
  assert.equal(validPeriodLengths(NaN, 7), false);
  assert.equal(validPeriodLengths(Infinity, 7), false);
  assert.equal(validPeriodLengths([7], 7), false);
  assert.equal(validPeriodLengths(7n, 7), false);
});
