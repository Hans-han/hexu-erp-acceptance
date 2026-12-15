import { useEffect, useState } from 'react';

const TIMEOUT_MS = 25000;

const ERR_TIMEOUT = '请求超时，请重试';
const ERR_UNAVAILABLE = '服务暂不可用，请稍后重试';
const ERR_UNAUTHORIZED = '未登录或登录已过期';
const ERR_FORBIDDEN = '无权访问该数据';

const KNOWN_ERRORS = new Set([
  ERR_TIMEOUT,
  ERR_UNAVAILABLE,
  ERR_UNAUTHORIZED,
  ERR_FORBIDDEN,
]);

function createAbortError() {
  const err = new Error('请求已取消');
  err.name = 'AbortError';
  return err;
}

function normalizeApiPath(path) {
  if (typeof path !== 'string' || !path.startsWith('/api/')) return null;
  if (
    path.includes('//') ||
    path.includes('\\') ||
    path.includes('#') ||
    /[\u0000-\u001f\u007f]/.test(path) ||
    /%5c/i.test(path)
  ) {
    return null;
  }

  const base =
    typeof window !== 'undefined' && window.location && window.location.origin
      ? window.location.origin
      : 'http://localhost';

  let url;
  try {
    url = new URL(path, base);
  } catch {
    return null;
  }

  if (url.origin !== base || url.username || url.password || url.hash) return null;
  if (
    !url.pathname.startsWith('/api/') ||
    url.pathname.includes('//') ||
    url.pathname.includes('\\')
  ) {
    return null;
  }

  const normalized = `${url.pathname}${url.search}`;
  if (normalized.includes('//') || normalized.includes('\\')) return null;
  return normalized;
}

function notifyExpired() {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent('hexu:expired'));
  }
}

export async function api(path, { signal } = {}) {
  const safePath = normalizeApiPath(path);
  if (!safePath) {
    throw new Error(ERR_UNAVAILABLE);
  }

  if (signal?.aborted) {
    throw createAbortError();
  }

  const controller = new AbortController();
  let timedOut = false;

  const onCallerAbort = () => {
    controller.abort();
  };

  if (signal) {
    signal.addEventListener('abort', onCallerAbort, { once: true });
  }

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, TIMEOUT_MS);

  try {
    let response;
    try {
      response = await fetch(safePath, {
        method: 'GET',
        credentials: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
        headers: {
          Accept: 'application/json',
        },
        signal: controller.signal,
      });
    } catch {
      if (signal?.aborted) throw createAbortError();
      if (timedOut) throw new Error(ERR_TIMEOUT);
      throw new Error(ERR_UNAVAILABLE);
    }

    if (response.redirected || response.type === 'opaqueredirect') {
      throw new Error(ERR_UNAVAILABLE);
    }

    if (response.status === 401) {
      notifyExpired();
      throw Object.assign(new Error(ERR_UNAUTHORIZED), {status:401});
    }

    if (response.status === 403) {
      throw Object.assign(new Error(ERR_FORBIDDEN), {status:403});
    }

    if (response.status === 408 || response.status === 504) {
      throw new Error(ERR_TIMEOUT);
    }

    if (!response.ok) {
      throw new Error(ERR_UNAVAILABLE);
    }

    let json;
    try {
      json = await response.json();
    } catch {
      if (signal?.aborted) throw createAbortError();
      if (timedOut) throw new Error(ERR_TIMEOUT);
      throw new Error(ERR_UNAVAILABLE);
    }

    if (signal?.aborted) {
      throw createAbortError();
    }

    if (json === null || typeof json !== 'object' || Array.isArray(json)) {
      throw new Error(ERR_UNAVAILABLE);
    }

    return json;
  } finally {
    clearTimeout(timer);
    if (signal) {
      signal.removeEventListener('abort', onCallerAbort);
    }
  }
}

export function useRead(path) {
  const activePath = typeof path === 'string' && path.trim() !== '' ? path : '';
  const [nonce, setNonce] = useState(0);
  const [state, setState] = useState(() => ({
    path: activePath,
    nonce: 0,
    data: null,
    loading: Boolean(activePath),
    error: null,
  }));

  if (state.path !== activePath || state.nonce !== nonce) {
    setState({
      path: activePath,
      nonce,
      data: null,
      loading: Boolean(activePath),
      error: null,
    });
  }

  useEffect(() => {
    if (!activePath) return undefined;

    let cancelled = false;
    const controller = new AbortController();

    api(activePath, { signal: controller.signal })
      .then((result) => {
        if (cancelled || controller.signal.aborted) return;
        setState((prev) =>
          prev.path === activePath && prev.nonce === nonce
            ? { path: activePath, nonce, data: result, loading: false, error: null }
            : prev
        );
      })
      .catch((err) => {
        if (cancelled || controller.signal.aborted || err?.name === 'AbortError') return;
        const message =
          typeof err?.message === 'string' && KNOWN_ERRORS.has(err.message)
            ? err.message
            : ERR_UNAVAILABLE;
        setState((prev) =>
          prev.path === activePath && prev.nonce === nonce
            ? { path: activePath, nonce, data: null, loading: false, error: message }
            : prev
        );
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [activePath, nonce]);

  const retry = () => {
    if (activePath) {
      setNonce((n) => n + 1);
    }
  };

  if (!activePath) {
    return { data: null, loading: false, error: null, retry };
  }

  const matched = state.path === activePath && state.nonce === nonce;
  if (!matched) {
    return { data: null, loading: true, error: null, retry };
  }

  return {
    data: state.data,
    loading: state.loading,
    error: state.error,
    retry,
  };
}
