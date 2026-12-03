/* Invoice Desk: shared browser code for every page.
 *
 * No framework and no build step. Each page loads this file, then its own script.
 * Everything shared is on window.App:
 *   h(), fill(), icon()  build DOM nodes. Text always goes in as text nodes, so data
 *                        from the API or a PDF can never be read as HTML.
 *   api()                JSON fetch helper (answered by mock.js when the URL has ?mock=1)
 *   money(), day(), ...  display formatting. Money arrives as strings like "10240.00";
 *                        the browser only formats it and never does sums with it.
 *   RunView              the stage timeline + decision card for one run. Used by the
 *                        Run page (/) and the run detail page (/runs/{id}).
 */
(function () {
  'use strict';

  const MOCK = new URLSearchParams(location.search).get('mock') === '1';
  const POLL_MS = 600;   // how often a running run is fetched again
  const REVEAL_MS = 150; // gap between stages that finished between two polls

  // ---------- DOM helpers ----------

  // h('a', {href: '/x', class: 'btn', onclick: fn}, 'text', childNode, [more]).
  // Strings become text nodes; null/undefined/false children and attributes are skipped
  // (so pass ARIA booleans as strings: 'aria-expanded': 'false').
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') el.className = value;
      else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
      else el.setAttribute(key, value === true ? '' : String(value));
    }
    return add(el, children);
  }

  function add(el, children) {
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false || child === '') continue;
      el.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return el;
  }

  // Replace an element's content (skipping empty children, unlike replaceChildren).
  function fill(el, ...children) {
    el.replaceChildren();
    return add(el, children);
  }

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const CIRCLE = 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z';
  const PAGE = 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z';
  // Stroke icons on a 24x24 grid. Fixed path data only, never anything from the API.
  const ICONS = {
    check: ['M20 6 9 17l-5-5'],
    x: ['M18 6 6 18', 'M6 6l12 12'],
    bang: ['M12 6v8', 'M12 18h.01'],
    minus: ['M6 12h12'],
    info: [CIRCLE, 'M12 11v5', 'M12 8h.01'],
    warn: [CIRCLE, 'M12 7.5v5', 'M12 16h.01'],
    checkCircle: [CIRCLE, 'M8.5 12.5l2.5 2.5 4.5-5'],
    xCircle: [CIRCLE, 'M15 9l-6 6', 'M9 9l6 6'],
    doc: [PAGE, 'M14 3v5h5', 'M9 13h6', 'M9 17h4'],
    logo: [PAGE, 'M14 3v5h5', 'M9 14.5l2 2 4-4'],
    upload: ['M12 15V4', 'M7.5 8.5 12 4l4.5 4.5', 'M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3'],
    download: ['M12 4v11', 'M7.5 10.5 12 15l4.5-4.5', 'M5 20h14'],
    external: ['M14 4h6v6', 'M20 4l-9 9', 'M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5'],
    chevronDown: ['M6 9l6 6 6-6'],
    chevronRight: ['M9 6l6 6-6 6'],
    play: ['M8 5.5v13l10-6.5z'],
    sparkle: ['M12 3.5l1.9 6.6 6.6 1.9-6.6 1.9-1.9 6.6-1.9-6.6-6.6-1.9 6.6-1.9z'],
    list: ['M9 6h11', 'M9 12h11', 'M9 18h11', 'M4.5 6h.01', 'M4.5 12h.01', 'M4.5 18h.01'],
    clock: [CIRCLE, 'M12 7v5l3 2'],
    inbox: ['M3 13h5l1.5 3h5l1.5-3h5', 'M5.5 5h13L21 13v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-5z'],
    user: ['M20 21a8 8 0 0 0-16 0', 'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0z'],
    refresh: ['M20 12a8 8 0 1 1-2.34-5.66', 'M20 4v5h-5'],
    scan: ['M4 8V5a1 1 0 0 1 1-1h3', 'M16 4h3a1 1 0 0 1 1 1v3', 'M20 16v3a1 1 0 0 1-1 1h-3', 'M8 20H5a1 1 0 0 1-1-1v-3', 'M7 12h10'],
    database: ['M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z', 'M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6', 'M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3'],
  };

  function icon(name, size = 16) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    const attrs = {
      viewBox: '0 0 24 24', width: size, height: size, fill: name === 'play' ? 'currentColor' : 'none',
      stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round',
      'aria-hidden': 'true', focusable: 'false',
    };
    for (const [key, value] of Object.entries(attrs)) svg.setAttribute(key, value);
    for (const d of ICONS[name] || []) {
      const path = document.createElementNS(SVG_NS, 'path');
      path.setAttribute('d', d);
      svg.append(path);
    }
    return svg;
  }

  // ---------- Formatting ----------

  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
    'September', 'October', 'November', 'December'];
  const DECIMAL = /^(-)?(\d+)(?:\.(\d+))?$/;

  const isEmpty = (v) => v === null || v === undefined || v === '';
  const groupThousands = (digits) => digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');

  // "10240.00" -> "$10,240.00". Works on the string itself, so no floating point is involved.
  function money(value, currency) {
    if (isEmpty(value)) return '—';
    const m = DECIMAL.exec(String(value).trim());
    if (!m) return String(value);
    const cents = ((m[3] || '') + '00').slice(0, 2);
    const amount = `${groupThousands(m[2])}.${cents}`;
    const code = currency || 'USD';
    const text = code === 'USD' ? `$${amount}` : `${amount} ${code}`;
    return m[1] ? `−${text}` : text;
  }

  // Whole dollars for a headline number: "63187.95" -> "$63,188"; a million or more -> "$1.2M".
  function moneyShort(value) {
    if (isEmpty(value)) return '—';
    const n = Number(value); // display only
    if (!Number.isFinite(n)) return String(value);
    const sign = n < 0 ? '−' : '';
    if (Math.abs(n) >= 1e6) return `${sign}$${(Math.abs(n) / 1e6).toFixed(1)}M`;
    return `${sign}$${groupThousands(String(Math.round(Math.abs(n))))}`;
  }

  // "400.00" -> "400", "0.30" -> "0.3", "1200" -> "1,200"
  function qty(value) {
    if (isEmpty(value)) return '—';
    const m = DECIMAL.exec(String(value).trim());
    if (!m) return String(value);
    const frac = (m[3] || '').replace(/0+$/, '');
    return (m[1] ? '−' : '') + groupThousands(m[2]) + (frac ? `.${frac}` : '');
  }

  // "2026-11-12" -> "Nov 12, 2026". Parsed by hand so a time zone can't shift the day.
  function day(value) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(value || '');
    return m ? `${MONTHS[m[2] - 1]} ${Number(m[3])}, ${m[1]}` : (isEmpty(value) ? '—' : String(value));
  }

  // "2026-10" -> "October 2026"
  function month(value) {
    const m = /^(\d{4})-(\d{2})$/.exec(value || '');
    return m ? `${MONTH_NAMES[m[2] - 1]} ${m[1]}` : (isEmpty(value) ? '—' : String(value));
  }

  // ISO timestamp -> Date. A timestamp without a time zone is taken as UTC.
  function parseTime(value) {
    if (isEmpty(value)) return null;
    let s = String(value).trim().replace(' ', 'T').replace(/(\.\d{3})\d+/, '$1');
    if (!/(Z|[+-]\d\d:?\d\d)$/i.test(s)) s += 'Z';
    const d = new Date(s);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  // -> "Dec 2, 10:42 AM" in the viewer's time zone (year added when it isn't this year)
  function dateTime(value) {
    const d = parseTime(value);
    if (!d) return '—';
    const clock = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
    const year = d.getFullYear() !== new Date().getFullYear() ? `, ${d.getFullYear()}` : '';
    return `${MONTHS[d.getMonth()]} ${d.getDate()}${year}, ${clock}`;
  }

  function fullDateTime(value) {
    const d = parseTime(value);
    return d ? d.toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'medium' }) : '';
  }

  // 0 -> "<1 ms", 84 -> "84 ms", 6240 -> "6.2 s", 75000 -> "1 min 15 s"
  function duration(ms) {
    if (isEmpty(ms) || !Number.isFinite(Number(ms))) return '';
    const n = Number(ms);
    if (n < 1) return '<1 ms'; // most rule stages finish within a millisecond
    if (n < 1000) return `${Math.round(n)} ms`;
    if (n < 60000) return `${(n / 1000).toFixed(1)} s`;
    const s = Math.round(n / 1000);
    return `${Math.floor(s / 60)} min ${s % 60} s`;
  }

  function bytes(n) {
    n = Number(n);
    if (!Number.isFinite(n)) return '—';
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
    return `${(n / 1024 / 1024).toFixed(1)} MB`;
  }

  function count(n) {
    return isEmpty(n) || !Number.isFinite(Number(n)) ? '—' : Number(n).toLocaleString('en-US');
  }

  function plural(n, one, many) {
    return `${count(n)} ${Number(n) === 1 ? one : (many || `${one}s`)}`;
  }

  const WORDS = { po: 'PO', id: 'ID', sha256: 'SHA-256', ai: 'AI', pdf: 'PDF', ms: 'ms' };
  // "remaining_before" -> "Remaining before", "po_number" -> "PO number"
  function humanize(key) {
    const text = String(key).split(/[_\s]+/).filter(Boolean)
      .map((w) => WORDS[w.toLowerCase()] || w.toLowerCase()).join(' ');
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  // ---------- Talking to the server ----------

  class ApiError extends Error {
    constructor(status, message) {
      super(message);
      this.status = status;
    }
  }

  // Returns parsed JSON, or throws ApiError with a message that can be shown as-is.
  async function api(path, { method = 'GET', json, form } = {}) {
    if (MOCK) return window.MockApi.request(method, path, json || form);
    const options = { method, headers: { Accept: 'application/json' } };
    if (json !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(json);
    }
    if (form) options.body = form; // FormData: the browser sets the multipart header itself
    let res;
    try {
      res = await fetch(path, options);
    } catch (err) {
      throw new ApiError(0, "Can't reach the server. Check that it's running, then try again.");
    }
    let data = null;
    try { data = await res.json(); } catch (err) { /* empty or non-JSON body */ }
    if (!res.ok) throw new ApiError(res.status, errorMessage(res.status, data));
    return data;
  }

  // FastAPI errors look like {"detail": "..."} or {"detail": [{"msg": "..."}]}.
  function errorMessage(status, data) {
    const detail = data && data.detail;
    if (typeof detail === 'string' && detail) return detail;
    if (Array.isArray(detail) && detail.length) {
      return detail.map((d) => d && d.msg).filter(Boolean).join('; ') || 'The request was not valid.';
    }
    if (status === 404) return 'Not found.';
    if (status === 413) return 'That file is too large.';
    if (status >= 500) return 'The server hit an error. Try again in a moment.';
    return `The request failed (HTTP ${status}).`;
  }

  let configPromise = null;
  let configCache = null; // the resolved /api/config, for code that can't wait (the review form)
  function config() { // fetched once per page
    if (!configPromise) {
      configPromise = api('/api/config')
        .then((cfg) => { configCache = cfg; return cfg; })
        .catch((err) => { configPromise = null; throw err; });
    }
    return configPromise;
  }

  // Internal link that keeps ?mock=1, so mock mode survives navigation.
  function href(path, params = {}) {
    const url = new URL(path, location.origin);
    for (const [key, value] of Object.entries(params)) {
      if (!isEmpty(value)) url.searchParams.set(key, value);
    }
    if (MOCK) url.searchParams.set('mock', '1');
    return url.pathname + url.search + url.hash;
  }

  // ---------- Page shell: top bar with nav and reader chip ----------

  const NAV = [['run', '/', 'Run'], ['dashboard', '/dashboard', 'Dashboard'], ['data', '/data', 'Data'], ['how', '/how', 'How it works']];

  function renderShell() {
    const page = document.body.dataset.page;
    const label = h('span', null);
    const chip = h('span', { class: 'reader-chip', hidden: true }, h('span', { class: 'dot', 'aria-hidden': 'true' }), label);
    const header = document.getElementById('topbar');
    fill(header, h('div', { class: 'topbar-inner' },
      h('a', { class: 'brand', href: href('/') }, h('span', { class: 'brand-mark' }, icon('logo', 17)), 'Invoice Desk'),
      h('nav', { class: 'nav', 'aria-label': 'Main' }, NAV.map(([key, path, text]) => h('a', {
        href: href(path),
        // a run's detail page is reached from the dashboard, so that tab stays lit
        'aria-current': key === page || (page === 'detail' && key === 'dashboard') ? 'page' : null,
      }, text))),
      chip));

    if (MOCK) {
      header.before(h('div', { class: 'mock-banner', role: 'note' },
        'Mock mode: fake data for checking layouts. Remove ?mock=1 from the address to use the real server.'));
      // links written in the HTML keep mock mode too
      document.querySelectorAll('main a[href^="/"]').forEach((a) => {
        const path = a.getAttribute('href');
        if (!path.startsWith('/api/') && !path.startsWith('/static/')) a.setAttribute('href', href(path));
      });
    }

    config().then((cfg) => {
      const reader = (cfg && cfg.reader) || {};
      const text = reader.mode === 'text';
      label.textContent = reader.label || (text ? 'Text parser' : 'AI reader');
      chip.classList.toggle('is-text', text);
      chip.title = text
        ? 'No AI key is set, so a text parser reads digital PDFs. Scans cannot be read.'
        : 'Claude reads the PDF. Every decision is made by plain rules.';
      chip.hidden = false;
    }).catch(() => { /* the chip stays hidden if the config can't be loaded */ });
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      document.head.append(h('script', { src, onload: resolve, onerror: () => reject(new Error(`Couldn't load ${src}`)) }));
    });
  }

  // Page scripts wait for this before they call the API.
  const ready = (MOCK ? loadScript('/static/mock.js') : Promise.resolve()).then(renderShell);

  // ---------- Small shared pieces ----------

  // `tone` is the colour: an invoice approved on review is cleared, so it is green.
  const DECISIONS = {
    approved: { label: 'Approved', icon: 'check', tone: 'approved' },
    needs_review: { label: 'Needs review', icon: 'bang', tone: 'needs_review' },
    rejected: { label: 'Rejected', icon: 'x', tone: 'rejected' },
    approved_on_review: { label: 'Approved on review', icon: 'check', tone: 'approved' },
    rejected_on_review: { label: 'Rejected on review', icon: 'x', tone: 'rejected' },
  };

  function statusPill(status, large) {
    const info = DECISIONS[status];
    return h('span', { class: `pill${info ? ` pill-${info.tone}` : ''}${large ? ' pill-lg' : ''}` },
      info ? icon(info.icon, 14) : null, info ? info.label : humanize(status || 'unknown'));
  }

  // Where an invoice stands now: the rules' decision, or, once a person has approved or
  // rejected a held invoice, that review ("approved_on_review", "rejected_on_review").
  // A review closed by a reset decided nothing, so the hold stands.
  function outcome(decisionStatus, reviewStatus) {
    if (decisionStatus === 'needs_review' && (reviewStatus === 'approved' || reviewStatus === 'rejected')) {
      return `${reviewStatus}_on_review`;
    }
    return decisionStatus;
  }

  // The pill for a run: running, error, or its decision.
  function runPill(run, large) {
    const size = large ? ' pill-lg' : '';
    if (run.status === 'running') {
      return h('span', { class: `pill pill-running${size}` }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), 'Running');
    }
    if (run.status === 'error') return h('span', { class: `pill pill-error${size}` }, icon('warn', 14), 'Error');
    const decided = run.decision_status || (run.decision && run.decision.status);
    return statusPill(outcome(decided, run.review_status || (run.review && run.review.status)), large);
  }

  function poStatusPill(status) {
    if (!status) return null;
    return h('span', { class: `pill ${status === 'open' ? 'pill-open' : 'pill-closed'}` }, humanize(status));
  }

  // What a person did with a held invoice: run.review.status. `short` is for table cells.
  const REVIEW_TAGS = {
    open: ['tag-hold', 'Review open', 'Open'],
    approved: ['tag-ok', 'Approved on review', 'Approved'],
    rejected: ['tag-reject', 'Rejected on review', 'Rejected'],
    closed_by_reset: ['', 'Review closed by reset', 'Closed by reset'],
  };
  function reviewTag(state, short) {
    if (!state) return null;
    const [cls, long, brief] = REVIEW_TAGS[state] || ['', humanize(state), humanize(state)];
    return h('span', { class: `tag ${cls}`.trim() }, short ? brief : long);
  }

  // Next to the pill of a reviewed run: where it started. The pill already says how the
  // review ended; a review closed by a reset keeps its "Needs review" pill and says so here.
  function historyTag(state) {
    if (state === 'approved' || state === 'rejected') {
      return h('span', { class: 'tag tag-hold', title: 'The rules held this invoice for a person to check' }, 'Held by the rules');
    }
    return reviewTag(state);
  }

  function toast(message, kind = 'ok') {
    let box = document.querySelector('.toasts');
    if (!box) {
      box = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' });
      document.body.append(box);
    }
    const el = h('div', { class: `toast toast-${kind}` }, icon(kind === 'error' ? 'warn' : 'checkCircle', 16), h('span', null, message));
    box.append(el);
    setTimeout(() => el.remove(), 5000);
  }

  function alertBox(kind, title, text, action) {
    return h('div', { class: `alert alert-${kind}`, role: kind === 'error' ? 'alert' : null },
      icon(kind === 'info' ? 'info' : 'warn', 18),
      h('div', null, h('div', { class: 'alert-title' }, title), text ? h('div', null, text) : null),
      action || h('span', null));
  }

  function emptyState({ iconName = 'inbox', title, text, action }) {
    return h('div', { class: 'empty' },
      h('div', { class: 'empty-icon' }, icon(iconName, 22)),
      h('h3', null, title), text ? h('p', null, text) : null, action || null);
  }

  function loadingLine(text) {
    return h('div', { class: 'loading-line', role: 'status' }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), text);
  }

  // Key/value grid. Each pair is [label, value, {wide, flag}]. An undefined value leaves
  // the pair out; null or '' shows a dash (the field exists but is empty).
  function kv(pairs) {
    const items = pairs.filter((p) => p && p[1] !== undefined).map(([label, value, opts = {}]) => {
      const empty = isEmpty(value);
      return h('div', { class: opts.wide ? 'wide' : null },
        h('dt', null, label),
        h('dd', { class: empty ? 'empty-value' : (opts.flag ? 'flag' : null) }, empty ? '—' : value));
    });
    return items.length ? h('dl', { class: 'kv' }, items) : null;
  }

  // columns: [{label, value: row => text|node, num (right-align), cls, hide: 'sm'|'md'}]
  function dataTable(columns, rows, { rowClass, onRowClick, caption, className } = {}) {
    const cellClass = (c, base) => [base, c.hide ? `hide-${c.hide}` : '', c.cls || ''].join(' ').trim() || null;
    return h('div', { class: 'table-wrap' },
      h('table', { class: `data ${className || ''}`.trim() },
        caption ? h('caption', { class: 'visually-hidden' }, caption) : null,
        h('thead', null, h('tr', null, columns.map((c) => h('th', { scope: 'col', class: cellClass(c, c.num ? 'num' : '') }, c.label)))),
        h('tbody', null, rows.map((row) => h('tr', {
          class: rowClass ? rowClass(row) : null,
          onclick: onRowClick ? (event) => onRowClick(row, event) : null,
        }, columns.map((c) => h('td', { class: cellClass(c, c.num ? 'num' : '') }, c.value(row))))))));
  }

  function block(title, ...content) {
    return h('div', { class: 'detail-block' }, h('h4', { class: 'detail-title' }, title), content);
  }

  // A billed-vs-total bar. The percentage is only used to draw it; the amounts shown
  // next to it are the server's own strings.
  function meter(billed, total, closed) {
    const t = Number(total);
    const b = Number(billed || 0);
    const pct = t > 0 ? Math.min(100, Math.max(0, (b / t) * 100)) : 0;
    const bar = h('span', null);
    bar.style.width = `${pct}%`;
    return h('div', { class: `meter${closed ? ' is-closed' : ''}`, role: 'img', 'aria-label': `${Math.round(pct)}% billed` }, bar);
  }

  function billedMeter(po) {
    return h('div', { class: 'meter-row' },
      meter(po.billed_value, po.total, po.status === 'closed'),
      h('span', null, `${money(po.billed_value || '0')} billed of ${money(po.total)}`,
        po.remaining_value !== undefined ? ` · ${money(po.remaining_value)} left` : ''));
  }

  const isObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
  const asFinding = (f) => (typeof f === 'string' ? { message: f } : (f || {})); // "not checked" items are plain strings

  // ---------- Run view ----------

  // The eight stages in pipeline order. `does` is shown while a stage waits, `doing`
  // while it runs; once it has run, the server's own title and summary are shown.
  const STAGES = [
    { key: 'receive', title: 'Receive file', does: 'PDF check, page count, text layer or scan', doing: 'Opening the PDF…' },
    { key: 'read', title: 'Read invoice', ai: true, does: 'Turns the PDF into invoice fields', doing: 'Claude is reading the invoice. This takes a few seconds…' },
    { key: 'verify', title: 'Check the reading', does: 'Document type, key fields, arithmetic, text cross-check', doing: 'Checking the reading…' },
    { key: 'vendor', title: 'Match vendor', does: 'Approved vendor list', doing: 'Looking up the vendor…' },
    { key: 'po', title: 'Find purchase order', does: 'PO lookup, or the likely PO if none is printed', doing: 'Finding the purchase order…' },
    { key: 'duplicates', title: 'Duplicate check', does: 'Against the ledger and invoices waiting for review', doing: 'Looking for duplicates…' },
    { key: 'amounts', title: 'Compare with PO', does: 'Lines, quantities, balance, deposit, tolerance, tax', doing: 'Comparing with the PO…' },
    { key: 'decision', title: 'Decide & record', does: 'Outcome, reason, owner and next step', doing: 'Deciding…' },
  ];
  const FINISHED = ['done', 'skipped', 'failed'];
  const GLYPHS = { ok: 'check', note: 'check', hold: 'bang', reject: 'x', failed: 'x', skipped: 'minus' };
  const RESULT_TAGS = { note: ['tag-note', 'Note'], hold: ['tag-hold', 'Hold'], reject: ['tag-reject', 'Reject'], failed: ['tag-reject', 'Error'], skipped: ['', 'Skipped'] };
  const SPOKEN = { ok: 'Passed', note: 'Passed with a note', hold: 'Hold', reject: 'Reject', failed: 'Error', skipped: 'Skipped', running: 'Running', pending: 'Waiting' };

  // A stage the run never needed (an earlier stage already rejected or stopped it).
  const isSkipped = (s) => s.status === 'skipped' || s.result === 'skipped';

  // Stages run one after another, so the finished ones are always at the front.
  function countFinished(stages) {
    let n = 0;
    while (n < stages.length && FINISHED.includes(stages[n].status)) n += 1;
    return n;
  }

  // "Read invoice (AI)" / "Read invoice (text parser)" -> "Read invoice": the badge next
  // to the title already says which reader was used.
  function stageTitle(stage) {
    const title = String(stage.title || stage.def.title);
    return stage.def.ai ? title.replace(/\s*\([^)]*\)\s*$/, '') : title;
  }

  function stageBadge(def, reader) {
    if (!def.ai) return h('span', { class: 'tag', title: 'Decided by plain rules' }, 'Rules');
    if (reader === 'text') return h('span', { class: 'tag', title: 'No AI key: read by the text parser' }, icon('list', 11), 'Parser');
    return h('span', { class: 'tag tag-ai', title: 'Read by AI' }, icon('sparkle', 11), 'AI');
  }

  class RunView {
    constructor(root, { live = false, onSettled = null } = {}) {
      this.root = root;
      this.live = live;           // Run page: the decision card goes under the timeline
      this.onSettled = onSettled; // called once the run has finished and is fully shown
      this.token = 0;
      this.stop();
    }

    // Cancel timers and forget the current run. A fetch still in flight is ignored
    // because its token no longer matches.
    stop() {
      clearTimeout(this.pollTimer);
      clearTimeout(this.revealTimer);
      clearInterval(this.tickTimer);
      this.pollTimer = this.revealTimer = this.tickTimer = null;
      this.token += 1;
      this.run = null;
      this.stages = STAGES.map((def) => ({ def, status: 'pending' }));
      this.revealed = 0;   // how many stages are shown in their final state
      this.failures = 0;
      this.lost = false;   // polling gave up after repeated failures
      this.settled = false;
      this.autoOpened = false;
      this.outcomeFor = null;
      this.headerFor = null;
      this.pillKey = null;
    }

    // The Run page before anything has run: a short explainer and the eight stages.
    showIdle() {
      this.stop();
      const badges = STAGES.map((def) => h('span', { class: 'badge-slot' }, stageBadge(def, null)));
      fill(this.root, h('section', { class: 'card idle', 'aria-label': 'Live run' },
        emptyState({
          iconName: 'doc',
          title: 'Nothing running yet',
          text: 'Upload an invoice or press Run on a sample. Each of the eight checks appears here as it runs, then the decision.',
        }),
        h('ol', { class: 'timeline ghost', 'aria-label': 'The eight stages' }, STAGES.map((def, i) => h('li', { class: 'stage is-pending' },
          h('div', { class: 'stage-row' },
            h('span', { class: 'stage-icon', 'aria-hidden': 'true' }, String(i + 1)),
            h('span', { class: 'stage-text' },
              h('span', { class: 'stage-title' }, def.title, badges[i]),
              h('span', { class: 'stage-summary' }, def.does)),
            h('span', { class: 'stage-meta' })))))));
      // Without an AI key the read stage uses the text parser: say so before anything runs.
      config().then((cfg) => {
        const mode = cfg && cfg.reader && cfg.reader.mode;
        STAGES.forEach((def, i) => { if (def.ai) fill(badges[i], stageBadge(def, mode)); });
      }).catch(() => { /* keep the default badge */ });
    }

    // Show run `id`. fresh = the user just started it, so the timer counts from now.
    open(id, { fresh = false } = {}) {
      this.stop();
      this.id = id;
      this.startedAt = fresh ? Date.now() : null;
      this.build();
      this.poll();
    }

    // Fetch once more (after a review) and redraw.
    async refresh() {
      const token = this.token;
      try {
        const run = await api(`/api/runs/${encodeURIComponent(this.id)}`);
        if (token === this.token) this.update(run);
      } catch (err) {
        toast(err.message, 'error');
      }
    }

    // Detail page: play the recorded stages again. Nothing is re-processed.
    replay() {
      if (!this.run || this.run.status === 'running') return;
      clearTimeout(this.revealTimer);
      this.revealTimer = null;
      this.revealed = 0;
      this.autoOpened = false;
      for (const row of this.rows) {
        row.sig = null;
        row.finished = false;
        this.setOpen(row, false);
      }
      this.reveal();
    }

    async poll() {
      const token = this.token;
      try {
        const run = await api(`/api/runs/${encodeURIComponent(this.id)}`);
        if (token !== this.token) return;
        this.failures = 0;
        this.lost = false;
        fill(this.els.problem);
        this.update(run);
        if (run.status === 'running') this.pollTimer = setTimeout(() => this.poll(), POLL_MS);
      } catch (err) {
        if (token !== this.token) return;
        if (err.status === 404) {
          this.showMissing();
          return;
        }
        this.failures += 1;
        if (this.failures <= 5) { // brief hiccup: keep the view and try again
          fill(this.els.problem, alertBox('warn', 'Lost contact with the server', `${err.message} Retrying…`));
          this.pollTimer = setTimeout(() => this.poll(), 1500);
          return;
        }
        // Give up: stop everything that says "still running", then offer a retry.
        this.showLost();
        fill(this.els.problem, alertBox('error', 'Lost contact with the server', err.message,
          h('button', { class: 'btn btn-sm', type: 'button', onclick: () => { this.failures = 0; this.poll(); } }, 'Retry')));
        this.settle();
      }
    }

    // Polling gave up: nothing on screen may still say "running" (pill, clock, spinner).
    showLost() {
      this.lost = true;
      if (this.run) this.render();
    }

    update(run) {
      this.run = run;
      const byKey = {};
      for (const s of run.stages || []) byKey[s.key] = s;
      this.stages = STAGES.map((def) => Object.assign({ status: 'pending' }, byKey[def.key], { def }));
      this.revealed = Math.min(this.revealed, countFinished(this.stages));
      this.reveal();
    }

    // Show finished stages one at a time, REVEAL_MS apart, so a burst of fast rule
    // stages between two polls still reads as a sequence. The durations shown are
    // the real ones the server recorded.
    reveal() {
      if (this.revealTimer) { // a step is already scheduled; just redraw with the new data
        this.render();
        return;
      }
      const finished = countFinished(this.stages);
      if (this.revealed < finished) {
        this.revealed += 1;
        // Skipped stages did no work: show them all at once, so none of them spins or says
        // "Comparing with the PO…" after an earlier stage already decided the run.
        while (this.revealed < finished && isSkipped(this.stages[this.revealed])) this.revealed += 1;
        this.revealTimer = setTimeout(() => { this.revealTimer = null; this.reveal(); }, REVEAL_MS);
      }
      this.render();
      if (this.revealed >= finished && this.run.status !== 'running') this.afterReveal();
    }

    // Still moving on screen: the server is still working, or we are still revealing.
    isActive() {
      return !this.lost && !!this.run && (this.run.status === 'running' || this.revealed < countFinished(this.stages));
    }

    // ----- building and drawing -----

    build() {
      const el = (this.els = {});
      el.progress = h('div', { class: 'run-progress' });
      el.title = h('h2', null, 'Loading run…');
      el.meta = h('div', { class: 'run-meta' });
      el.pill = h('span', { class: 'run-pills' });
      el.elapsedText = h('span', null);
      el.elapsed = h('span', { class: 'elapsed', hidden: true }, icon('clock', 13), el.elapsedText);
      // Built once and only its text changes, so the spinner keeps turning smoothly.
      el.liveText = h('span', null);
      el.live = h('p', { class: 'run-live', hidden: true }, h('span', { class: 'spinner', 'aria-hidden': 'true' }), el.liveText);
      el.problem = h('div', { class: 'run-problem' });
      el.announce = h('p', { class: 'visually-hidden', 'aria-live': 'polite' });
      const head = h('section', { class: 'card run-head', 'aria-label': 'Run' },
        el.progress,
        h('div', { class: 'run-head-top' },
          h('div', { class: 'run-file' },
            h('span', { class: 'file-icon' }, icon('doc', 18)),
            h('div', { class: 'run-file-text' }, el.title, el.meta)),
          h('div', { class: 'run-status' }, el.pill, el.elapsed)),
        el.live, el.problem, el.announce);
      this.rows = STAGES.map((def) => this.buildRow(def));
      el.timeline = h('section', { class: 'card', 'aria-label': 'Stages' },
        h('ol', { class: 'timeline' }, this.rows.map((row) => row.li)));
      el.outcome = h('div', { class: 'run-outcome', hidden: true });
      fill(this.root, h('div', { class: 'run-view' },
        this.live ? [head, el.timeline, el.outcome] : [head, el.outcome, el.timeline]));
    }

    buildRow(def) {
      const row = { def, sig: null, finished: false, built: false };
      row.icon = h('span', { class: 'stage-icon', 'aria-hidden': 'true' });
      row.spoken = h('span', { class: 'visually-hidden' });
      row.title = h('span', { class: 'stage-title' });
      row.summary = h('span', { class: 'stage-summary' });
      row.bar = h('span', { class: 'stage-bar', hidden: true });
      row.duration = h('span', null);
      const chevron = icon('chevronDown', 16);
      chevron.classList.add('chev');
      row.button = h('button', { class: 'stage-row', type: 'button', disabled: true, 'aria-controls': `stage-${def.key}` },
        row.icon,
        h('span', { class: 'stage-text' }, row.spoken, row.title, row.summary, row.bar),
        h('span', { class: 'stage-meta' }, row.duration, chevron));
      row.body = h('div', { class: 'stage-body', id: `stage-${def.key}`, hidden: true });
      row.button.addEventListener('click', () => this.setOpen(row, row.body.hidden));
      row.li = h('li', { class: 'stage is-pending' }, row.button, row.body);
      return row;
    }

    render() {
      if (!this.run) return;
      this.renderHeader();
      this.rows.forEach((row, i) => this.renderRow(row, i));
      this.renderOutcome();
    }

    renderHeader() {
      const run = this.run;
      const el = this.els;
      // Rebuilt only when the run or its status changes, not on every poll: rebuilding
      // would swap the links under the mouse and drop keyboard focus.
      const headerKey = `${run.id}|${run.status}`;
      if (this.headerFor !== headerKey) {
        this.headerFor = headerKey;
        el.title.textContent = run.file_name || `Run #${run.id}`;
        if (!this.live) document.title = `Run #${run.id} · ${run.file_name || 'Invoice Desk'}`;
        fill(el.meta,
          h('span', null, `Run #${run.id}`),
          h('span', null, run.source === 'sample' ? 'Sample file' : 'Upload'),
          h('span', { title: fullDateTime(run.created_at) }, dateTime(run.created_at)),
          h('a', { href: `/api/runs/${encodeURIComponent(run.id)}/file`, target: '_blank', rel: 'noopener' }, 'View PDF', icon('external', 12)),
          this.live ? h('a', { href: href(`/runs/${encodeURIComponent(run.id)}`) }, 'Open run page') : null,
          !this.live && run.status !== 'running'
            ? h('button', { class: 'link-btn', type: 'button', onclick: () => this.replay() }, icon('refresh', 12), 'Replay stages')
            : null);
      }

      // The Run page waits for the reveal to finish; the detail page shows the outcome at once.
      // Once a person has reviewed a held invoice, the pill says what they decided and a tag
      // next to it keeps the history: the rules held it first.
      const active = !this.lost && (this.live ? this.isActive() : run.status === 'running');
      const review = (run.review || {}).status;
      let pillKey = active ? 'running' : `${run.status}:${(run.decision && run.decision.status) || run.decision_status}:${review}`;
      if (this.lost) pillKey = 'lost';
      if (pillKey !== this.pillKey) {
        this.pillKey = pillKey;
        if (this.lost) fill(el.pill, h('span', { class: 'pill pill-error pill-lg' }, icon('warn', 14), 'Connection lost'));
        else {
          fill(el.pill, runPill(active ? { status: 'running' } : run, true),
            !active && review && review !== 'open' ? historyTag(review) : null);
        }
      }

      const total = this.stages.length;
      el.progress.style.width = `${(this.revealed / total) * 100}%`;
      el.progress.style.opacity = active ? '1' : '0';
      el.live.hidden = !active;
      if (active) {
        const next = Math.min(this.revealed, total - 1);
        el.liveText.textContent = `Step ${next + 1} of ${total}: ${this.doingText(this.stages[next].def)}`;
      }

      // The stopwatch ticks while the server is working (see tick()).
      const ticking = !this.lost && run.status === 'running';
      if (ticking && !this.tickTimer) this.tickTimer = setInterval(() => this.tick(), 100);
      if (!ticking && this.tickTimer) {
        clearInterval(this.tickTimer);
        this.tickTimer = null;
      }
      this.tick();
    }

    // While the server works: seconds since the run started, ticking. As soon as it is done
    // the clock shows the time the server measured (plain while the stages are still being
    // revealed, then "Done in ..."), so it never runs on past the real time.
    tick() {
      const run = this.run;
      if (!run) return;
      if (this.lost) {
        this.els.elapsed.hidden = true;
        return;
      }
      let text;
      if (run.status === 'running') {
        const created = parseTime(run.created_at);
        const start = this.startedAt || (created ? created.getTime() : Date.now());
        text = `${(Math.max(0, Date.now() - start) / 1000).toFixed(1)} s`;
      } else {
        const took = duration(run.duration_ms);
        const revealing = this.live && this.isActive();
        text = !took ? '' : (revealing ? took : `${run.status === 'error' ? 'Stopped after' : 'Done in'} ${took}`);
      }
      this.els.elapsedText.textContent = text;
      this.els.elapsed.hidden = !text;
      this.els.elapsed.title = run.status === 'running' ? 'Time since the run started' : 'Processing time measured on the server';
    }

    doingText(def) {
      return def.ai && this.run && this.run.reader === 'text' ? "Parsing the PDF's text layer…" : def.doing;
    }

    // What a row shows right now: its real result once revealed, a spinner for the
    // next stage while the run is active, otherwise "waiting".
    rowState(i) {
      const s = this.stages[i];
      if (i < this.revealed) {
        if (s.status === 'failed') return 'failed';
        if (s.status === 'skipped' || s.result === 'skipped') return 'skipped';
        return GLYPHS[s.result] ? s.result : 'ok';
      }
      return i === this.revealed && this.isActive() && !isSkipped(s) ? 'running' : 'pending';
    }

    renderRow(row, i) {
      const s = this.stages[i];
      const state = this.rowState(i);
      const finished = i < this.revealed;
      const active = this.isActive();
      const sig = [state, active, s.summary, s.duration_ms, (s.findings || []).length, this.run.reader,
        (this.run.review || {}).status].join('|'); // a review changes what some panels say
      if (sig === row.sig) return; // nothing changed for this row
      row.sig = sig;

      const justDone = finished && !row.finished;
      row.finished = finished;
      row.li.className = `stage is-${state}${finished ? ' is-done' : ''}${justDone ? ' just-done' : ''}`;
      fill(row.icon, GLYPHS[state] ? icon(GLYPHS[state], 15) : (state === 'pending' ? String(i + 1) : null));
      row.spoken.textContent = `${SPOKEN[state]}: `;

      const tag = RESULT_TAGS[state];
      fill(row.title, stageTitle(s), stageBadge(row.def, this.run.reader),
        tag ? h('span', { class: `tag ${tag[0]}`, 'aria-hidden': 'true' }, tag[1]) : null);

      let summary;
      if (state === 'running') summary = this.doingText(row.def);
      else if (state === 'pending') summary = active ? row.def.does : 'Not run';
      else summary = s.summary || (state === 'skipped' ? 'Skipped' : '');
      row.summary.textContent = summary;
      row.bar.hidden = state !== 'running';
      row.duration.textContent = finished && state !== 'skipped' ? duration(s.duration_ms) : '';

      // Only finished stages with something to show can be opened.
      const hasDetails = (s.findings && s.findings.length) || (isObject(s.details) && Object.keys(s.details).length)
        || (row.def.key === 'read' && this.run.extracted);
      row.button.disabled = !(finished && hasDetails);
      if (row.button.disabled) {
        row.button.removeAttribute('aria-expanded');
        this.setOpen(row, false);
      } else {
        row.button.setAttribute('aria-expanded', String(!row.body.hidden));
      }
      row.built = false; // details are rebuilt from the latest data when opened
      if (!row.body.hidden) this.setOpen(row, true);
    }

    setOpen(row, open) {
      if (open && row.button.disabled) return;
      if (open && !row.built) {
        const nodes = stageDetails(this.stages[this.rows.indexOf(row)], this.run).filter(Boolean);
        fill(row.body, nodes.length ? nodes : h('p', { class: 'muted' }, 'Nothing more was recorded for this stage.'));
        row.built = true;
      }
      row.body.hidden = !open;
      if (!row.button.disabled) row.button.setAttribute('aria-expanded', String(open));
    }

    // The stage whose finding became the headline, so the decision can point at it.
    evidenceIndex() {
      const code = this.run && this.run.decision && this.run.decision.code;
      if (!code) return -1;
      return this.stages.findIndex((s) => (s.findings || []).some((f) => f && f.code === code));
    }

    showStage(i, scroll = true) {
      const row = this.rows[i];
      if (!row || row.button.disabled) return;
      this.setOpen(row, true);
      if (scroll) {
        row.li.scrollIntoView({ behavior: 'smooth', block: 'start' });
        row.button.focus({ preventScroll: true });
      }
    }

    renderOutcome() {
      const run = this.run;
      const ready = run.status !== 'running' && (!this.live || !this.isActive());
      if (!ready) return;
      if (this.outcomeFor !== run) {
        this.outcomeFor = run;
        fill(this.els.outcome, run.status === 'error' ? errorCard(run) : decisionCard(run, this));
        this.els.outcome.hidden = false;
      }
      if (!this.settled) {
        const d = run.decision || {};
        this.els.announce.textContent = run.status === 'error'
          ? 'The run stopped with an error.'
          : `Decision: ${(DECISIONS[d.status] || {}).label || 'unknown'}. ${d.headline || ''}`;
        if (this.live) this.els.outcome.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        this.settle();
      }
    }

    // Detail page: once the replay ends, open the stage behind the headline.
    afterReveal() {
      if (this.autoOpened) return;
      this.autoOpened = true;
      if (!this.live) {
        const i = this.evidenceIndex();
        if (i >= 0) this.showStage(i, false);
      }
    }

    settle() {
      if (this.settled) return;
      this.settled = true;
      if (this.onSettled) this.onSettled(this.run);
    }

    showMissing() {
      const id = this.id;
      this.stop();
      fill(this.root, h('section', { class: 'card' }, emptyState({
        iconName: 'inbox',
        title: 'Run not found',
        text: `There is no run #${id} on this server.`,
        action: h('a', { class: 'btn', href: href('/dashboard') }, 'Back to the dashboard'),
      })));
      this.settle();
    }
  }

  // ---------- Decision card ----------

  // One line under the status pill: what the outcome means, and for a held invoice,
  // what has happened to it since (run.review.status).
  const KICKERS = {
    approved: 'Cleared for payment. Payment itself runs in another system.',
    needs_review: 'Held for a person to check before it is paid.',
    rejected: 'Not payable as sent.',
  };
  const REVIEWED_KICKERS = {
    approved: 'Held by the rules, then approved on review: cleared for payment.',
    rejected: 'Held by the rules, then rejected on review. It will not be paid.',
    closed_by_reset: 'Held for review, but the review was closed by a demo data reset before anyone decided.',
  };

  function decisionCard(run, view) {
    const d = run.decision || {};
    const status = d.status || run.decision_status;
    const reviewStatus = (run.review || {}).status;
    const shown = outcome(status, reviewStatus); // the pill and the card's colour follow the review
    const kicker = (status === 'needs_review' && REVIEWED_KICKERS[reviewStatus]) || KICKERS[status];
    const evidence = view.evidenceIndex();
    const po = d.po_number && d.po_inferred ? `${d.po_number} (inferred, not printed)` : d.po_number;
    const facts = [['Vendor', d.vendor], ['Invoice', d.invoice_number], ['PO', po]].filter(([, v]) => !isEmpty(v));
    // Only a cleared invoice has an amount payable; otherwise it is just what the invoice asks for.
    const cleared = status === 'approved' || reviewStatus === 'approved';
    // An approval's reason is its notes, listed below; a held or rejected one states the rule.
    const reason = status !== 'approved' && d.reason && d.reason !== d.headline ? d.reason : null;
    return h('section', { class: `card decision st-${(DECISIONS[shown] || {}).tone || status}`, 'aria-label': 'Decision' },
      h('div', { class: 'decision-top' },
        h('div', null, statusPill(shown, true), kicker ? h('p', { class: 'decision-kicker' }, kicker) : null),
        !isEmpty(d.amount) ? h('div', { class: 'decision-amount' },
          h('div', { class: 'label' }, cleared ? 'Amount payable' : 'Invoice amount'),
          h('div', { class: 'value' }, money(d.amount, d.currency))) : null),
      d.headline ? h('p', { class: 'decision-headline' }, d.headline) : null,
      reason ? h('p', { class: 'decision-reason' }, reason) : null,
      facts.length ? h('div', { class: 'decision-facts' }, facts.map(([k, v]) => h('span', null, `${k} `, h('b', null, v)))) : null,
      d.owner || d.next_step ? h('div', { class: 'next-step' },
        h('div', { class: 'owner' }, h('span', { class: 'label' }, 'Owner'), h('strong', null, icon('user', 14), d.owner || '—')),
        h('div', null, h('span', { class: 'label' }, 'Next step'), d.next_step || '—')) : null,
      evidence >= 0 ? h('p', { class: 'evidence' },
        h('button', { class: 'link-btn', type: 'button', onclick: () => view.showStage(evidence) },
          `See the evidence in “${stageTitle(view.stages[evidence])}”`, icon('chevronDown', 14))) : null,
      decisionLists(d),
      postingNote(run, d),
      reviewSection(run, view));
  }

  function decisionLists(d) {
    const columns = [];
    const other = (d.other_findings || []).map(asFinding);
    const notes = (d.notes || []).map(asFinding);
    const notChecked = (d.not_checked || []).map(asFinding);
    if (other.length) columns.push(h('div', null, h('h4', { class: 'detail-title' }, 'Also found'), bullets(other, 'hold')));
    if (notes.length) columns.push(h('div', null, h('h4', { class: 'detail-title' }, 'Notes'), bullets(notes, 'note')));
    if (notChecked.length) columns.push(h('div', null, h('h4', { class: 'detail-title' }, 'Not checked'), bullets(notChecked, 'none')));
    return columns.length ? h('div', { class: 'decision-lists' }, columns) : null;
  }

  function bullets(items, defaultSeverity) {
    const glyph = { reject: 'xCircle', hold: 'warn', note: 'info', none: 'minus' };
    return h('ul', { class: 'bullets' }, items.map((f) => {
      const sev = f.severity || defaultSeverity;
      const sub = [f.owner, f.next_step].filter(Boolean).join(' · ');
      return h('li', { class: `sev-${sev}` }, icon(glyph[sev] || 'info', 14),
        h('span', null, f.message || humanize(f.code || ''), sub ? h('span', { class: 'sub' }, sub) : null));
    }));
  }

  function postingNote(run, d) {
    const review = run.review || {};
    const posted = d.posted === true || review.status === 'approved';
    let text;
    if (posted) text = review.status === 'approved' ? 'Approved on review and posted to the ledger.' : 'Posted to the ledger, so the PO balance now includes this invoice.';
    else if (run.review_locked) text = 'Nothing posted yet: it stays held until it is approved on review.';
    else if ((run.review_actions || []).includes('approve')) text = 'Nothing posted yet. Approving it below posts it to the ledger.';
    else text = 'Nothing was posted to the ledger.';
    return h('div', { class: `decision-foot${posted ? ' is-posted' : ''}` }, icon(posted ? 'checkCircle' : 'info', 16), h('span', null, text));
  }

  // review_actions (from the server) says which buttons may be shown: ["approve", "reject"],
  // ["reject"] when there is nothing to post, or [] when the review is over.
  function reviewSection(run, view) {
    const review = run.review;
    if (review && review.status === 'closed_by_reset') return null; // the line under the pill says so
    if (review && review.status && review.status !== 'open') return reviewResult(review);
    const actions = run.review_actions || [];
    // review_locked comes with the run (read-only demo), so there is no race with /api/config.
    if (actions.length && (run.review_locked || (configCache && configCache.demo_readonly))) {
      return h('p', { class: 'card-sub' }, 'Read-only demo: approving and rejecting are turned off here, so this invoice stays held.');
    }
    return actions.length ? reviewForm(run, actions, view) : null;
  }

  function reviewResult(review) {
    const who = review.reviewer || 'a reviewer';
    const when = review.decided_at || review.closed_at;
    const text = {
      approved: `Approved on review by ${who}`,
      rejected: `Rejected on review by ${who}`,
    }[review.status] || humanize(review.status);
    const glyph = { approved: 'checkCircle', rejected: 'xCircle' }[review.status] || 'info';
    return h('div', { class: 'review-box' }, h('div', { class: 'review-done' }, icon(glyph, 18),
      h('div', null, h('strong', null, text), when ? h('span', { class: 'muted' }, ` · ${dateTime(when)}`) : null,
        review.note ? h('blockquote', null, review.note) : null)));
  }

  const NAME_KEY = 'invoice-desk:reviewer'; // remembered per browser for convenience only
  function savedName() {
    try { return localStorage.getItem(NAME_KEY) || ''; } catch (err) { return ''; }
  }
  function saveName(name) {
    try { localStorage.setItem(NAME_KEY, name); } catch (err) { /* private mode: not remembered */ }
  }

  function reviewForm(run, actions, view) {
    const note = h('textarea', { class: 'textarea', id: 'review-note', rows: 3, maxlength: 2000, placeholder: 'What did you check? For example: "Buyer confirmed the fee by email."' });
    const name = h('input', { class: 'input', id: 'review-name', autocomplete: 'name', placeholder: 'Your name', value: savedName() });
    const error = h('div', { class: 'field-error', role: 'alert', hidden: true });
    const buttons = [];

    const showError = (message) => {
      fill(error, icon('warn', 16), h('span', null, message));
      error.hidden = false;
    };

    async function submit(action) {
      const text = note.value.trim();
      if (!text) {
        showError('Add a short note first. It is saved with the decision.');
        note.focus();
        return;
      }
      const reviewer = name.value.trim() || 'Reviewer';
      saveName(name.value.trim());
      error.hidden = true;
      buttons.forEach((b) => { b.disabled = true; });
      try {
        const updated = await api(`/api/runs/${encodeURIComponent(run.id)}/review`, { method: 'POST', json: { action, note: text, reviewer } });
        toast(action === 'approve' ? 'Approved and posted to the ledger.' : 'Rejected. Nothing was posted.');
        if (updated && Array.isArray(updated.stages)) view.update(updated); // the server answers with the updated run
        else await view.refresh();
        // The card was rebuilt with the outcome; keep keyboard focus on it.
        const card = view.els.outcome.querySelector('.decision');
        if (card) {
          card.setAttribute('tabindex', '-1');
          card.focus({ preventScroll: true });
        }
      } catch (err) {
        showError(err.message);
        buttons.forEach((b) => { b.disabled = false; });
      }
    }

    if (actions.includes('reject')) {
      buttons.push(h('button', { class: 'btn btn-danger', type: 'button', onclick: () => submit('reject') }, icon('x', 14), 'Reject with note'));
    }
    if (actions.includes('approve')) {
      buttons.push(h('button', { class: 'btn btn-primary', type: 'button', onclick: () => submit('approve') }, icon('check', 14), 'Approve with note'));
    }
    return h('div', { class: 'review-box' },
      h('h3', null, 'Review'),
      h('p', { class: 'card-sub' }, actions.includes('approve')
        ? 'Approving posts this invoice to the ledger. Rejecting closes it. Your note is kept with the run either way.'
        : 'This invoice can only be rejected: approving needs a known vendor and purchase order.'),
      h('label', { class: 'visually-hidden', for: 'review-note' }, 'Review note'),
      note,
      h('div', { class: 'review-row' },
        h('label', { class: 'visually-hidden', for: 'review-name' }, 'Your name'), name,
        h('span', { class: 'spacer' }), buttons),
      error);
  }

  function errorCard(run) {
    return h('section', { class: 'card card-pad', 'aria-label': 'Error' },
      alertBox('error', 'This run stopped with an error. Nothing was posted to the ledger.',
        run.error || 'Something went wrong while processing the file.'));
  }

  // ---------- Stage detail panels ----------
  // One small view per stage, written against the `details` that app/checks.py and
  // app/pipeline.py record (the shape is noted above each view). A view take()s the
  // fields it shows; whatever is left is still listed underneath by genericDetails(),
  // so nothing the server sends is ever hidden.

  function stageDetails(stage, run) {
    const details = isObject(stage.details) ? { ...stage.details } : {};
    const take = (key) => { // read a field and remove it from the "everything else" list
      const value = details[key];
      delete details[key];
      return value === null ? undefined : value;
    };
    const view = DETAIL_VIEWS[stage.key];
    const nodes = view ? view(take, run) : [];
    return [findingsList(stage.findings), ...nodes, ...genericDetails(details)];
  }

  function findingsList(findings) {
    if (!findings || !findings.length) return null;
    return h('div', { class: 'findings' }, findings.map(asFinding).map((f) => {
      const sev = f.severity || 'note';
      return h('div', { class: `finding sev-${sev}` },
        icon({ reject: 'xCircle', hold: 'warn' }[sev] || 'info', 16),
        h('div', null,
          h('div', { class: 'finding-msg' }, f.message || humanize(f.code || 'finding')),
          f.owner || f.next_step ? h('div', { class: 'finding-meta' },
            f.owner ? h('span', null, h('b', null, 'Owner: '), f.owner) : null,
            f.next_step ? h('span', null, h('b', null, 'Next step: '), f.next_step) : null) : null));
    }));
  }

  // Format a value using its key as a hint: "unit_price" -> money, "invoice_date" -> date.
  const PLAIN_NUMBER = /(pct|rate|score|count|pages|^line$|_line$|^id$|_id$|_checked$)/;
  const QUANTITY = /(qty|quantity)/;
  const MONEY_KEY = /(amount|price|total|tax|deposit|drift|remaining|billed|allowed|limit|payable|value)/;
  function auto(key, value) {
    if (isEmpty(value)) return '—';
    if (typeof value === 'boolean') return value ? 'Yes' : 'No';
    if (Array.isArray(value)) return value.map((v) => auto(key, v)).join(', ');
    if (isObject(value)) return Object.entries(value).map(([k, v]) => `${humanize(k)}: ${auto(k, v)}`).join(' · ');
    const k = String(key).toLowerCase();
    const numeric = DECIMAL.test(String(value).trim());
    if (numeric && PLAIN_NUMBER.test(k)) return String(value);
    if (numeric && QUANTITY.test(k)) return qty(value);
    if (numeric && MONEY_KEY.test(k)) return money(value);
    if (k.endsWith('_ms')) return duration(value);
    if (/(^|_)at$/.test(k)) return dateTime(value);
    if (/date$/.test(k)) return day(value);
    if (/month$/.test(k)) return month(value);
    return String(value);
  }

  // Plain layout for detail fields that no view shows: values in a grid, lists of
  // records as tables.
  function genericDetails(obj) {
    const pairs = [];
    const blocks = [];
    for (const [key, value] of Object.entries(obj)) {
      if (Array.isArray(value) && value.length && value.every(isObject)) {
        const keys = [...new Set(value.flatMap((row) => Object.keys(row)))];
        blocks.push(block(humanize(key), dataTable(keys.map((k) => ({
          label: humanize(k), num: QUANTITY.test(k) || MONEY_KEY.test(k), value: (row) => auto(k, row[k]),
        })), value)));
      } else if (!(Array.isArray(value) && !value.length)) {
        pairs.push([humanize(key), auto(key, value)]);
      }
    }
    return [kv(pairs), ...blocks];
  }

  const asMoney = (v) => (v === undefined ? undefined : money(v));
  const shortHash = (s) => `${String(s).slice(0, 10)}…${String(s).slice(-6)}`;

  // ["text", "scan"] -> "1 text page, 1 scanned page"
  function describePages(kinds) {
    if (!Array.isArray(kinds) || !kinds.length) return undefined; // the file never opened
    const scans = kinds.filter((k) => k === 'scan').length;
    if (!scans) return 'Digital PDF (text layer on every page)';
    if (scans === kinds.length) return 'Scanned image (no text layer)';
    return `${plural(kinds.length - scans, 'text page')}, ${plural(scans, 'scanned page')}`;
  }

  const INVOICE_FIELDS = [
    ['Document type', 'document_type', humanize],
    ['Vendor', 'vendor_name'],
    ['Invoice number', 'invoice_number'],
    ['Invoice date', 'invoice_date', day],
    ['Due date', 'due_date', day],
    ['PO number', 'po_number'],
    ['Service period', 'service_period_text'],
    ['Currency', 'currency'],
    ['Subtotal', 'subtotal', money],
    ['Tax', 'tax_amount', money],
    ['Total', 'total', money],
    ['Deposit deducted', 'deposit_applied', money],
    ['Amount due', 'amount_due', money],
  ];

  // The fields as the reader returned them. A dash means "not printed"; "Unreadable"
  // means printed but illegible (the reader never guesses).
  function invoiceFields(inv) {
    const unreadable = new Set(inv.unreadable_fields || []);
    const pairs = INVOICE_FIELDS.map(([label, key, format]) => {
      if (unreadable.has(key)) return [label, 'Unreadable', { flag: true }];
      const value = inv[key];
      return [label, isEmpty(value) ? null : (format ? format(value) : String(value))];
    });
    if (inv.deposit_reference) pairs.push(['Deposit reference', inv.deposit_reference]);
    const others = [...unreadable].filter((key) => !INVOICE_FIELDS.some((f) => f[1] === key));
    if (others.length) pairs.push(['Also unreadable', others.map(humanize).join(', '), { flag: true, wide: true }]);
    if (inv.vendor_address) pairs.push(['Vendor address', inv.vendor_address, { wide: true }]);
    if (inv.bill_to) pairs.push(['Bill to', inv.bill_to, { wide: true }]);
    return kv(pairs);
  }

  function linesTable(lines) {
    return dataTable([
      { label: 'Description', value: (l) => l.description || '—' },
      { label: 'Qty', num: true, value: (l) => qty(l.quantity) },
      { label: 'Unit price', num: true, value: (l) => money(l.unit_price) },
      { label: 'Amount', num: true, value: (l) => money(l.amount) },
    ], lines);
  }

  // One line of the verify checklist. ok: true = passed, false = failed, null = not checked.
  function checkItem(c) {
    const state = c.ok === true ? 'pass' : (c.ok === false ? 'fail' : 'skip');
    return h('li', { class: `check ${state}` },
      h('span', { class: 'check-icon', 'aria-hidden': 'true' }, icon({ pass: 'check', fail: 'x', skip: 'minus' }[state], 12)),
      h('span', null,
        h('span', { class: 'visually-hidden' }, `${{ pass: 'Passed', fail: 'Failed', skip: 'Not checked' }[state]}: `),
        h('span', { class: 'check-label' }, c.name || ''),
        isEmpty(c.detail) || repeats(c.name, c.detail) ? null : h('span', { class: 'check-detail' }, ` — ${c.detail}`)));
  }

  // "It is an invoice — invoice": a detail that only repeats the end of the label adds nothing.
  function repeats(label, detail) {
    const tail = String(detail).trim().toLowerCase();
    const text = String(label || '').trim().toLowerCase();
    return tail !== '' && (text === tail || text.endsWith(` ${tail}`));
  }

  function vendorRecord(vendor, printed, matchedOn) {
    return h('div', { class: 'record' },
      h('div', { class: 'record-head' },
        h('strong', null, vendor.name),
        h('span', { class: 'tag' }, vendor.id),
        h('span', { class: 'tag tag-ok' }, icon('check', 11), 'Approved vendor')),
      kv([
        ['Name on the invoice', printed],
        ['Matched alias', matchedOn && matchedOn !== vendor.name ? matchedOn : undefined],
        ['City', vendor.city],
        ['Payment terms', vendor.terms],
        ['Category', vendor.category],
        ['Also known as', (vendor.aliases || []).join(', ') || null],
      ]));
  }

  function poRecord(po, inferred) {
    const about = [po.description, po.buyer && `Buyer: ${po.buyer}`].filter(Boolean).join(' · ');
    return h('div', { class: 'record' },
      h('div', { class: 'record-head' },
        h('strong', null, po.number),
        poStatusPill(po.status),
        inferred ? h('span', { class: 'tag tag-hold' }, 'Inferred: not printed on the invoice') : null,
        po.recurring ? h('span', { class: 'tag' }, 'Monthly') : null),
      about ? h('p', { class: 'muted' }, about) : null,
      billedMeter(po),
      dataTable([
        { label: 'Line', value: (l) => String(l.line) },
        { label: 'Description', value: (l) => l.description },
        { label: 'Unit', hide: 'sm', value: (l) => l.unit || '—' },
        { label: 'Ordered', num: true, value: (l) => qty(l.qty) },
        { label: 'Unit price', num: true, value: (l) => money(l.unit_price) },
        { label: 'Billed', num: true, value: (l) => qty(l.billed_qty) },
        { label: 'Remaining', num: true, value: (l) => qty(l.remaining_qty) },
      ], po.lines || []));
  }

  // The duplicate check's side-by-side rows: [{field, this, other}]. Rows where both
  // invoices agree are highlighted, because that is why they look like duplicates.
  function compareTable(rows) {
    const show = (field, value) => {
      if (isEmpty(value)) return '—';
      if (/date/i.test(field)) return day(value);
      if (/month/i.test(field)) return month(value);
      return String(value); // amounts arrive already formatted ("$4,500.00")
    };
    const shown = rows.map((r) => [r.field, show(r.field, r.this), show(r.field, r.other)]);
    return dataTable([
      { label: h('span', { class: 'visually-hidden' }, 'Field'), cls: 'cell-label', value: (r) => r[0] },
      { label: 'This invoice', value: (r) => r[1] },
      { label: 'Already on file', value: (r) => r[2] },
    ], shown, { rowClass: (r) => (r[0] !== 'Status' && r[1] !== '—' && r[1] === r[2] ? 'row-same' : null) });
  }

  // A positive price difference gets a "+" so it reads as "more than the PO".
  const signedMoney = (v) => (Number(v) > 0 ? `+${money(v)}` : money(v));

  // Each invoice line next to the PO line it was matched to (po_line null = no match).
  function amountsTable(lines) {
    // Lump-sum PO lines are tracked by value, the others by quantity. Going below zero
    // (billing more than is left) is shown in the warning colour.
    const left = (l, key) => {
      const text = l.lump_sum ? money(l[key]) : qty(l[key]);
      return String(l[key]).startsWith('-') ? h('span', { class: 'neg' }, text) : text;
    };
    return dataTable([
      {
        label: 'Invoice line',
        cls: 'cell-desc',
        value: (l) => [
          h('div', null, l.description || '—'),
          h('div', { class: 'cell-sub' }, isEmpty(l.po_line)
            ? h('span', { class: 'tag tag-hold' }, 'Not on the PO')
            : h('span', { title: l.po_description || '' }, `PO line ${l.po_line} · text match ${Number(l.score).toFixed(2)}`)),
        ],
      },
      { label: 'Qty', num: true, value: (l) => qty(l.qty) },
      { label: 'Price', num: true, value: (l) => money(l.unit_price) },
      { label: 'PO price', num: true, value: (l) => money(l.po_price) },
      { label: 'Amount', num: true, value: (l) => money(l.amount) },
      { label: 'Drift', num: true, value: (l) => signedMoney(l.drift) },
      {
        label: 'Left on PO line',
        num: true,
        value: (l) => (l.remaining_before === undefined ? '—' : [left(l, 'remaining_before'), ' → ', left(l, 'remaining_after')]),
      },
    ], lines, { rowClass: (l) => (isEmpty(l.po_line) ? 'row-warn' : null), className: 'amounts-table' });
  }

  // What approving this invoice posts (or posted) to the ledger.
  function postingBlock(posting, run) {
    const decided = (run.decision || {});
    const review = (run.review || {}).status;
    let title = 'Not posted';
    if (decided.posted || review === 'approved') title = 'Posted to the ledger';
    else if (decided.status === 'needs_review' && (!review || review === 'open')) title = 'Posts to the ledger if approved';
    return block(title,
      dataTable([
        { label: 'PO line', value: (a) => String(a.line) },
        { label: 'Qty', num: true, value: (a) => qty(a.qty) },
        { label: 'Value at PO price', num: true, value: (a) => money(a.value) },
      ], posting.allocations || []),
      kv([['Net value', asMoney(posting.net_value)], ['Price drift used', asMoney(posting.price_drift)]]));
  }

  const DETAIL_VIEWS = {
    // {sha256, size, pages, page_kinds: ["text"|"scan"]}. A file that can't be used is
    // explained by the finding above.
    receive(take) {
      const kinds = take('page_kinds');
      const opened = Array.isArray(kinds) && kinds.length > 0; // empty: the file never opened as a PDF
      const pages = take('pages');
      const size = take('size');
      const sha = take('sha256');
      return [kv([
        ['Pages', pages === undefined || !opened ? undefined : count(pages)],
        ['File size', size === undefined ? undefined : bytes(size)],
        ['Content', describePages(kinds)],
        ['SHA-256 fingerprint', sha ? h('span', { class: 'mono', title: sha }, shortHash(sha)) : undefined],
      ])];
    },

    // {invoice, reader, label, model, duration_ms, usage, raw}
    read(take, run) {
      const fromStage = take('invoice');
      const inv = run.extracted || fromStage || {};
      const reader = take('reader'); // "ai" | "text" (the record is also accepted nested under "reader")
      const meta = isObject(reader) ? reader
        : { reader, label: take('label'), model: take('model'), duration_ms: take('duration_ms'), usage: take('usage') };
      take('raw'); // the reader's raw answer is kept for audit; too long to show here
      const usage = meta.usage ? `${count(meta.usage.input_tokens)} tokens in, ${count(meta.usage.output_tokens)} out` : null;
      const readBy = [meta.label, duration(meta.duration_ms), usage].filter(Boolean).join(' · ');
      const lines = inv.lines || [];
      const ai = (meta.reader || run.reader) === 'ai';
      return [
        readBy ? h('p', { class: 'detail-note' }, icon(meta.reader === 'text' ? 'list' : 'sparkle', 14), `Read by ${readBy}`) : null,
        // When the read failed there are no fields: the finding above says why.
        run.extracted || fromStage ? invoiceFields(inv) : null,
        lines.length ? block(`Line items (${lines.length})`, linesTable(lines)) : null,
        // The AI's own words: shown for a person to look at, never used by the rules.
        inv.reader_notes ? alertBox('info', ai ? 'AI reader note (unverified)' : 'Reader note', inv.reader_notes) : null,
      ];
    },

    // {checks: [{name, ok, detail}], lines_total, subtotal_used}
    verify(take) {
      const checks = take('checks') || [];
      return [
        checks.length ? h('ul', { class: 'checks', 'aria-label': 'Checks' }, checks.map(checkItem)) : null,
        kv([['Sum of the lines', asMoney(take('lines_total'))], ['Subtotal used', asMoney(take('subtotal_used'))]]),
      ];
    },

    // matched: {vendor, printed_name, matched_on}; not matched: {printed_name, suggestions}
    vendor(take) {
      const vendor = take('vendor');
      const printed = take('printed_name');
      const matchedOn = take('matched_on');
      const suggestions = take('suggestions') || [];
      return [
        vendor ? vendorRecord(vendor, printed, matchedOn) : kv([['Name on the invoice', printed], ['On the approved list', 'No', { flag: true }]]),
        suggestions.length ? block('Similar names on the list (not a match)',
          h('ul', { class: 'plain-list' }, suggestions.map((name) => h('li', null, name)))) : null,
      ];
    },

    // {printed, po_number, inferred, po (with billed/remaining per line), candidates}
    po(take) {
      const po = take('po');
      const inferred = take('inferred');
      const printed = take('printed');
      const number = take('po_number');
      const candidates = take('candidates') || [];
      if (po) return [poRecord(po, inferred)];
      return [ // no usable PO: say what was printed, and what this vendor has open
        printed ? kv([['PO on the invoice', printed], ['Looked up as', number !== printed ? number : undefined]]) : null,
        candidates.length ? block('Open POs for this vendor',
          h('ul', { class: 'plain-list' }, candidates.map((c) => h('li', null, c)))) : null,
      ];
    },

    // {posted_checked, reviews_checked, same_file_runs, matched, compare: [{field, this, other}]}
    duplicates(take) {
      const posted = take('posted_checked');
      const reviews = take('reviews_checked');
      take('same_file_runs'); // a note finding says so when it matters
      take('matched'); // shown through `compare`
      const compare = take('compare') || [];
      return [
        posted === undefined ? null : h('p', { class: 'detail-note' }, icon('list', 14),
          `Compared with ${plural(posted, 'posted invoice')} and ${plural(reviews || 0, 'open review')} from this vendor.`),
        compare.length ? block('Side by side', compareTable(compare),
          h('p', { class: 'detail-note' }, 'Highlighted rows are the same on both invoices.')) : null,
      ];
    },

    // {po_number, inferred, lines, po_total, billed_before, remaining_before, net_value,
    //  remaining_after, deposit_applied, tax_amount, tolerance, proposed_posting}
    amounts(take, run) {
      const number = take('po_number');
      take('inferred'); // the PO stage already says so
      const lines = take('lines') || [];
      const tolerance = take('tolerance');
      const posting = take('proposed_posting');
      const after = take('remaining_after');
      const ifAny = (v) => (Number(v) > 0 ? money(v) : undefined); // display only: skip zero lines
      return [
        lines.length ? block(`Invoice lines against ${number}`, amountsTable(lines)) : null,
        kv([
          ['PO total', asMoney(take('po_total'))],
          ['Billed before', asMoney(take('billed_before'))],
          ['Left before', asMoney(take('remaining_before'))],
          ['This invoice at PO prices', asMoney(take('net_value'))],
          ['Left after', asMoney(after), { flag: String(after).startsWith('-') }],
          ['Deposit deducted', ifAny(take('deposit_applied'))],
          ['Sales tax (paid, not on the PO)', ifAny(take('tax_amount'))],
        ]),
        tolerance ? block('Price tolerance on this PO', kv([
          ['Limit', asMoney(tolerance.limit)],
          ['Used by earlier invoices', asMoney(tolerance.used_before)],
          ['Still available', asMoney(tolerance.allowed)],
          ['Price drift on this invoice', Number(tolerance.drift) > 0 ? signedMoney(tolerance.drift) : 'None'],
        ])) : null,
        posting ? postingBlock(posting, run) : null,
      ];
    },

    // {ledger_id}: the decision card shows the rest
    decision(take, run) {
      const entry = take('ledger_id');
      const review = run.review || {};
      let ledger = 'Not posted';
      if (entry !== undefined) ledger = `Entry #${entry}`;
      else if (review.status === 'approved') ledger = `Posted on review (entry #${review.ledger_id})`;
      return [kv([['Outcome', (DECISIONS[(run.decision || {}).status] || {}).label], ['Ledger', ledger]])];
    },
  };

  window.App = {
    ready, api, ApiError, config, href,
    h, fill, icon,
    money, moneyShort, qty, day, month, dateTime, fullDateTime, duration, bytes, count, plural, humanize,
    runPill, outcome, poStatusPill, reviewTag, meter, toast, alertBox, emptyState, loadingLine, kv, dataTable,
    RunView,
  };
})();
