// ui-preview/src/viewScope.js

const RANGE_PRESERVING_VIEWS = new Set(['daily', 'month', 'rebate']);

function hasClient(target) {
  if (!target || typeof target !== 'object') return false;
  const { client } = target;
  if (typeof client === 'string') return client.trim().length > 0;
  return typeof client === 'number' && Number.isFinite(client);
}

function normalizeTarget(source) {
  return {
    page: 'ads',
    client: source.client,
    account: source.account ?? '',
    view: source.view || 'daily',
  };
}

export function adTarget(route, last) {
  if (hasClient(route) && route.page === 'ads') {
    return normalizeTarget(route);
  }
  if (hasClient(last) && (last.page === undefined || last.page === 'ads')) {
    return normalizeTarget(last);
  }
  return null;
}

export function nextScope(context, route, day) {
  const prev = context && typeof context === 'object' ? context : {};
  const nextDay = day !== undefined && day !== null && day !== '' ? day : prev.day;

  const isWeeklyReset = Boolean(route && typeof route === 'object' && route.rebatePeriod === 'weekly');
  let nextRoute;
  if (route && typeof route === 'object') {
    if (isWeeklyReset) {
      const { rebatePeriod: _rebatePeriod, ...rest } = route;
      nextRoute = rest;
    } else {
      nextRoute = { ...route };
    }
  } else {
    nextRoute = route ?? null;
  }

  const prevAd = adTarget(prev.route, null);
  const nextAd = adTarget(nextRoute, null);

  const keepRange =
    !isWeeklyReset &&
    prevAd !== null &&
    nextAd !== null &&
    prevAd.client === nextAd.client &&
    prevAd.account === nextAd.account &&
    nextDay === prev.day &&
    RANGE_PRESERVING_VIEWS.has(prevAd.view) &&
    RANGE_PRESERVING_VIEWS.has(nextAd.view);

  const nextRange = keepRange && prev.range != null ? prev.range : null;
  const nextLast = adTarget(nextRoute, adTarget(prev.route, prev.last));

  return {
    route: nextRoute,
    day: nextDay,
    range: nextRange,
    last: nextLast,
  };
}

function isValidLength(value) {
  return Number.isInteger(value) && value >= 1 && value <= 366;
}

export function validPeriodLengths(days, refDays) {
  return isValidLength(days) && isValidLength(refDays);
}
