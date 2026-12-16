(() => {
  "use strict";

  const LOGIN_URL = "/api/login";
  const REQUEST_TIMEOUT_MS = 15000;

  const MSG = Object.freeze({
    emptyUsername: "请输入账号。",
    emptyPassword: "请输入密码。",
    invalidCredentials: "账号或密码错误，请重新输入。",
    tooManyRequests: "尝试次数过多，请稍后再试。",
    serverUnavailable: "登录服务暂不可用，请稍后重试。",
    timeout: "请求超时，请检查网络后重试。",
    networkError: "网络连接异常，请稍后重试。",
    submitting: "登录中…",
  });

  function init() {
    const form = document.getElementById("login");
    const usernameInput = document.getElementById("username");
    const passwordInput = document.getElementById("password");
    const errorEl = document.getElementById("error");
    const submitBtn = document.getElementById("submit");

    if (!form || !usernameInput || !passwordInput || !errorEl || !submitBtn) {
      return;
    }

    const defaultSubmitText = submitBtn.textContent || "登录";
    let submitting = false;

    function setError(message) {
      errorEl.textContent = message;
    }

    function clearError() {
      if (errorEl.textContent !== "") {
        errorEl.textContent = "";
      }
    }

    function setSubmitting(active) {
      submitting = active;
      submitBtn.disabled = active;
      if (active) {
        submitBtn.setAttribute("aria-busy", "true");
        submitBtn.textContent = MSG.submitting;
      } else {
        submitBtn.removeAttribute("aria-busy");
        submitBtn.textContent = defaultSubmitText;
      }
    }

    function clearPassword() {
      passwordInput.value = "";
    }

    function handleFailure(message, focusTarget) {
      clearPassword();
      setSubmitting(false);
      setError(message);
      if (focusTarget && typeof focusTarget.focus === "function") {
        focusTarget.focus();
      }
    }

    usernameInput.addEventListener("input", clearError);
    passwordInput.addEventListener("input", clearError);

    window.addEventListener("pageshow", () => {
      clearPassword();
      if (submitting) {
        setSubmitting(false);
      }
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();

      if (submitting) {
        return;
      }

      clearError();

      const username = usernameInput.value.trim();
      const password = passwordInput.value;

      if (!username) {
        setError(MSG.emptyUsername);
        usernameInput.focus();
        return;
      }

      if (password.length === 0) {
        setError(MSG.emptyPassword);
        passwordInput.focus();
        return;
      }

      setSubmitting(true);

      const controller = new AbortController();
      const timerId = window.setTimeout(() => {
        controller.abort();
      }, REQUEST_TIMEOUT_MS);

      try {
        const response = await window.fetch(LOGIN_URL, {
          method: "POST",
          headers: {
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
          },
          body: JSON.stringify({ username, password }),
          credentials: "same-origin",
          mode: "same-origin",
          redirect: "error",
          cache: "no-store",
          signal: controller.signal,
        });

        let payload = null;
        try {
          payload = await response.json();
        } catch (parseErr) {
          if (controller.signal.aborted) {
            throw parseErr;
          }
          payload = null;
        }

        if (
          response.ok &&
          payload !== null &&
          typeof payload === "object" &&
          payload.authenticated === true
        ) {
          clearPassword();
          // A fragment-only redirect can leave the login document mounted.
          // Reload the authenticated root, carrying only the stock card route.
          const target = window.location.hash === "#stock-alerts" ? "/#stock-alerts" : "/";
          window.history.replaceState(null, "", target);
          window.location.reload();
          return;
        }

        if (
          response.status === 401 ||
          response.status === 403 ||
          response.ok
        ) {
          handleFailure(MSG.invalidCredentials, passwordInput);
          return;
        }

        if (response.status === 429) {
          handleFailure(MSG.tooManyRequests, passwordInput);
          return;
        }

        handleFailure(MSG.serverUnavailable, passwordInput);
      } catch (err) {
        const isTimeout = Boolean(
          controller.signal.aborted || (err && err.name === "AbortError")
        );
        handleFailure(
          isTimeout ? MSG.timeout : MSG.networkError,
          passwordInput
        );
      } finally {
        window.clearTimeout(timerId);
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init, { once: true });
  } else {
    init();
  }
})();
