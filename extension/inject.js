// Runs in the page's own JavaScript world (manifest "world": "MAIN") so it can
// see the site's network calls and its board event bus. It only observes:
// every hook calls through to the original, and every error is swallowed so
// the site keeps working even if Chess King changes its code.
//
// Events go to content.js via window.postMessage. See RECON.md for why each
// hook exists.
(() => {
  'use strict';
  if (window.__ckLogger) return;
  const PAGE_ID = crypto.randomUUID();
  window.__ckLogger = { pageId: PAGE_ID };

  const MAX_STRING = 5000;      // per string inside a board event
  const MAX_EVENT_JSON = 20000; // per board event payload
  // Keep in sync with server/cklogger/privacy.py. Not plain "token": the
  // board's answerToken is the move you played.
  const SECRET_KEY = /verificationtoken|csrf|xsrf|passw|secret|cookie|^authoriz|access_?token|auth_?token|refresh_?token|id_?token|api_?key|^token$/i;
  const NOISY = new Set(['mouseup', 'renderBoardElements', 'soundMove', 'soundGameStart', 'soundGameEnd', 'manualBoardResize']);
  const HINT_TRIGGERS = new Set(['taskMoveStats', 'afterMoveSequenceDone', 'taskSolveStats']);

  // peek() reads a Knockout value without subscribing whatever the site is
  // currently computing to it, so logging can't change how the page updates.
  const unwrap = (v) => {
    try {
      if (!(window.ko && ko.isObservable && ko.isObservable(v))) return v;
      return typeof v.peek === 'function' ? v.peek() : v();
    } catch { return undefined; }
  };

  // Copy a site object into plain JSON-safe data: no functions, DOM nodes,
  // cycles or secrets, with depth and size limits.
  function snap(v, depth, seen, maxDepth) {
    v = unwrap(v);
    if (v == null || typeof v === 'number' || typeof v === 'boolean') return v;
    if (typeof v === 'string') return v.length > MAX_STRING ? v.slice(0, MAX_STRING) + '…' : v;
    if (typeof v !== 'object') return undefined;
    if (v instanceof Node || v === window) return undefined;
    if (seen.has(v)) return '[circular]';
    if (depth >= maxDepth) return '[…]';
    seen.add(v);
    if (Array.isArray(v)) return v.slice(0, 50).map((x) => snap(x, depth + 1, seen, maxDepth));
    const out = {};
    let n = 0;
    for (const k in v) {
      if (n >= 60) break;
      if (SECRET_KEY.test(k)) continue;
      let x;
      try { x = v[k]; } catch { continue; }
      const r = snap(x, depth + 1, seen, maxDepth);
      if (r !== undefined) { out[k] = r; n++; }
    }
    return out;
  }

  function scrub(o) {
    if (Array.isArray(o)) return o.map(scrub);
    if (o && typeof o === 'object') {
      const out = {};
      for (const [k, v] of Object.entries(o)) if (!SECRET_KEY.test(k)) out[k] = scrub(v);
      return out;
    }
    return o;
  }

  // Where we are: from the page's view model when available, else the URL.
  function context() {
    const ctx = { course_id: null, lesson_id: null, task_id: null, grid_index: null };
    const m = location.pathname.match(/\/course\/([^/]+)/);
    if (m) ctx.course_id = m[1];
    const lm = location.hash.match(/lesson=([^;&]+)/);
    const tm = location.hash.match(/task=([^;&]+)/);
    if (lm) ctx.lesson_id = lm[1];
    if (tm) ctx.task_id = tm[1];
    try {
      const vm = window.app.taskController.vm;
      const c = unwrap(vm.courseId), t = unwrap(vm.activeTaskId), i = unwrap(vm.activeTaskIndex);
      if (c != null) ctx.course_id = String(c);
      if (t != null) ctx.task_id = String(t);
      if (typeof i === 'number') ctx.grid_index = i;
    } catch {}
    return ctx;
  }

  function emit(kind, name, data) {
    try {
      window.postMessage({
        __ckLogger: 1,
        ev: {
          event_id: crypto.randomUUID(), page_id: PAGE_ID, ts_ms: Date.now(),
          kind, name, url: location.pathname + location.hash, ...context(), data,
        },
      }, location.origin);
    } catch {}
  }

  // --- Network: puzzle loads and solves (/learning/...) --------------------

  function trackedUrl(url) {
    try {
      const u = new URL(url, location.href);
      return u.origin === location.origin && u.pathname.startsWith('/learning/') ? u : null;
    } catch { return null; }
  }

  function cleanBody(body) {
    if (body == null) return null;
    try {
      if (typeof body === 'string') {
        try { return scrub(JSON.parse(body)); } catch {}
        if (body.includes('=')) return scrub(Object.fromEntries(new URLSearchParams(body)));
        return body.slice(0, MAX_STRING);
      }
      if (body instanceof URLSearchParams) return scrub(Object.fromEntries(body));
      if (body instanceof FormData) {
        const o = {};
        for (const [k, v] of body.entries()) if (typeof v === 'string') o[k] = v;
        return scrub(o);
      }
    } catch {}
    return '[' + Object.prototype.toString.call(body) + ']';
  }

  function logNetwork(method, u, body, status, text, started) {
    emit('network', u.pathname, {
      method, path: u.pathname, query: scrub(Object.fromEntries(u.searchParams)),
      status, request_body: cleanBody(body), response_body: text,
      started_ms: started, duration_ms: Date.now() - started,
    });
  }

  const xhrOpen = XMLHttpRequest.prototype.open;
  const xhrSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    try { this.__ck = { method: String(method).toUpperCase(), url: String(url) }; } catch {}
    return xhrOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function (body) {
    try {
      const info = this.__ck;
      const u = info && trackedUrl(info.url);
      if (u) {
        const started = Date.now();
        this.addEventListener('loadend', () => {
          let text = null;
          try {
            if (this.responseType === '' || this.responseType === 'text') text = this.responseText;
            else if (this.responseType === 'json') text = JSON.stringify(this.response);
          } catch {}
          logNetwork(info.method, u, body, this.status, text, started);
        });
      }
    } catch {}
    return xhrSend.apply(this, arguments);
  };

  const origFetch = window.fetch;
  if (origFetch) {
    window.fetch = function (input, init) {
      let u = null, method = 'GET', body = null;
      try {
        u = trackedUrl(typeof input === 'string' ? input : (input && input.url) || String(input));
        method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
        body = init ? init.body : null;
      } catch {}
      const started = Date.now();
      const p = origFetch.apply(this, arguments);
      if (u) {
        p.then(
          (r) => r.clone().text().then((t) => logNetwork(method, u, body, r.status, t, started), () => {}),
          () => logNetwork(method, u, body, 0, null, started),
        );
      }
      return p;
    };
  }

  // --- Board event bus: your moves, refutations, solves --------------------

  function extract(name, data) {
    if (name === 'moveAttemptedByPlayer' && data) {
      const sq = (s) => (s ? String(unwrap(s.col)) + String(unwrap(s.row)) : null);
      const pc = data.from && data.from.piece;
      const cap = data.to && data.to.piece;
      return {
        from: sq(data.from), to: sq(data.to),
        piece: pc ? unwrap(pc.name) : null, color: pc ? unwrap(pc.color) : null,
        captured: cap ? unwrap(cap.name) : null,
        source: typeof data.source === 'string' ? data.source : null,
      };
    }
    const s = snap(data, 0, new WeakSet(), name.startsWith('task') ? 5 : 3);
    const json = JSON.stringify(s);
    return json && json.length > MAX_EVENT_JSON ? { truncated: true, json: json.slice(0, MAX_EVENT_JSON) } : s;
  }

  function hookBoard() {
    try {
      const bus = window.app && app.taskController && app.taskController.vm &&
        app.taskController.vm.cc && app.taskController.vm.cc.events;
      if (!bus || typeof bus.fireEvent !== 'function') return false;
      // fireEvent lives on the prototype, shared by every board on the page
      let owner = bus;
      while (owner && !Object.prototype.hasOwnProperty.call(owner, 'fireEvent')) owner = Object.getPrototypeOf(owner);
      if (!owner) return false;
      if (owner.__ckHooked) return true;
      const orig = owner.fireEvent;
      owner.fireEvent = function (name, data) {
        try {
          if (typeof name === 'string' && !NOISY.has(name)) {
            emit('board', name, extract(name, data));
            if (HINT_TRIGGERS.has(name)) scanVisibleText(name);
          }
        } catch {}
        return orig.apply(this, arguments);
      };
      owner.__ckHooked = true;
      emit('page', 'board_hooked', {});
      return true;
    } catch { return false; }
  }

  const hookTimer = setInterval(() => { if (hookBoard()) clearInterval(hookTimer); }, 500);

  // --- Visible text: hints and comments only exist on screen ---------------
  // The XML stores comments as string IDs, so read what's actually displayed.

  const TEXT_SELECTOR = '[class*="comment"], [class*="tutor"], [class*="hint"], [class*="prompt"], [class*="overlay"]';
  let lastTextKey = '';

  function visibleTexts() {
    const seen = new Set();
    const out = [];
    for (const el of document.querySelectorAll(TEXT_SELECTOR)) {
      if (el.closest('script, template, style, noscript')) continue;
      if (!el.offsetParent && getComputedStyle(el).position !== 'fixed') continue;
      const text = (el.innerText || '').trim();
      if (text.length < 2 || text.length > 2000 || seen.has(text)) continue;
      seen.add(text);
      out.push({ cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className).slice(0, 120), text });
      if (out.length >= 15) break;
    }
    return out;
  }

  function scanVisibleText(trigger) {
    for (const delay of [300, 1500]) {
      setTimeout(() => {
        try {
          const texts = visibleTexts();
          const key = JSON.stringify(texts.map((t) => t.text));
          if (key !== lastTextKey) {
            lastTextKey = key;
            emit('ui', 'visible_text', { trigger, texts });
          }
        } catch {}
      }, delay);
    }
  }

  // --- Page lifecycle ------------------------------------------------------

  document.addEventListener('DOMContentLoaded', () => {
    emit('page', 'page_load', { user_agent: navigator.userAgent, title: document.title });
  });
  window.addEventListener('hashchange', () => emit('page', 'hash_change', {}));
  document.addEventListener('visibilitychange', () => emit('page', 'visibility', { state: document.visibilityState }));
  window.addEventListener('pagehide', () => emit('page', 'page_unload', {}));
})();
