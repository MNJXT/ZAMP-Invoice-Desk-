/* Dashboard (/dashboard): totals, status filters and every run, newest first.
   Refreshes every 5 seconds while the tab is visible, keeping the current rows on
   screen while new data loads (no flashing). */
(function () {
  'use strict';
  const {
    h, fill, icon, api, href, money, moneyShort, duration, dateTime, fullDateTime,
    count, runPill, reviewTag, dataTable, emptyState, alertBox, loadingLine,
  } = App;

  const REFRESH_MS = 5000;
  const FILTERS = [
    { value: '', label: 'All', stat: 'total' },
    { value: 'approved', label: 'Approved', stat: 'approved' },
    { value: 'needs_review', label: 'Needs review', stat: 'needs_review' },
    { value: 'rejected', label: 'Rejected', stat: 'rejected' },
  ];
  const STATUS_ICONS = { approved: 'check', needs_review: 'bang', rejected: 'x' };

  let status = new URLSearchParams(location.search).get('status') || '';
  let loading = false;
  let again = false;       // a refresh was asked for while one was running
  let loadedOnce = false;
  let lastUpdated = null;
  let shown = '';          // the data on screen, so an unchanged refresh redraws nothing
  let epoch = null;        // the current demo epoch (each "Reset demo data" adds one)
  const chips = {};

  App.ready.then(() => {
    if (!FILTERS.some((f) => f.value === status)) status = '';
    buildChips();
    renderKpis({});
    fill(document.getElementById('runs-body'), loadingLine('Loading runs…'));
    refresh();
    setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  });

  async function refresh() {
    if (loading) {
      again = true;
      return;
    }
    loading = true;
    const wanted = status;
    try {
      const [stats, list] = await Promise.all([
        api('/api/stats'),
        api(`/api/runs?limit=200${wanted ? `&status=${encodeURIComponent(wanted)}` : ''}`),
      ]);
      if (wanted === status) { // ignore answers for a filter the user has already left
        // Redraw only when something changed: keeps keyboard focus and text selection
        // in the table across the 5-second refreshes.
        const key = JSON.stringify([wanted, stats, list]);
        if (key !== shown) {
          shown = key;
          renderKpis(stats || {});
          updateChips(stats || {});
          epoch = list && list.epoch;
          renderRuns((list && list.runs) || []);
        }
        loadedOnce = true;
        lastUpdated = new Date().toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', second: '2-digit' });
        setLive(true, `Updated ${lastUpdated} · refreshes every 5 s`);
      }
    } catch (err) {
      if (!loadedOnce) showLoadError(err);
      else setLive(false, `Couldn't refresh. Showing data from ${lastUpdated}.`);
    } finally {
      loading = false;
      if (again) {
        again = false;
        refresh();
      }
    }
  }

  function setLive(ok, text) {
    const el = document.getElementById('live');
    el.classList.toggle('is-stale', !ok);
    fill(el, h('span', { class: 'live-dot', 'aria-hidden': 'true' }), text);
  }

  // ---------- KPI tiles ----------

  function renderKpis(s) {
    const total = Number(s.total) || 0;
    const share = (n) => (s.total === undefined ? '' : total ? `${Math.round(((Number(n) || 0) / total) * 100)}% of runs` : 'No runs yet');
    const tiles = [
      { label: 'Runs', value: count(s.total), sub: [Number(s.before_reset) ? 'Since the last reset' : null, Number(s.errors) ? `${count(s.errors)} with an error` : null].filter(Boolean).join(' · ') || 'All runs so far' },
      // These three count the rules' decisions; the table's pills also show how a review ended.
      { label: 'Approved', status: 'approved', value: count(s.approved), sub: share(s.approved), hint: 'Approved by the rules' },
      { label: 'Needs review', status: 'needs_review', value: count(s.needs_review), sub: share(s.needs_review), hint: 'Held by the rules, including invoices since approved or rejected on review' },
      { label: 'Rejected', status: 'rejected', value: count(s.rejected), sub: share(s.rejected) },
      { label: 'Open reviews', iconName: 'user', value: count(s.open_reviews), sub: 'Waiting for a person' },
      { label: 'Avg time', iconName: 'clock', value: duration(s.avg_duration_ms) || '—', sub: 'File in to decision' },
      // Unlike the Approved tile (the rules' decision), this includes invoices approved on review.
      { label: 'Cleared for payment', value: moneyShort(s.approved_amount), exact: s.approved_amount, sub: Number(s.before_reset) ? 'Since the last reset, incl. approved on review' : 'Incl. approved on review' },
    ];
    fill(document.getElementById('kpis'), tiles.map((t) => h('div', { class: 'card kpi', title: t.hint || null },
      h('div', { class: 'kpi-label' },
        t.status ? h('span', { class: `ic-${t.status}` }, icon(STATUS_ICONS[t.status], 14)) : (t.iconName ? icon(t.iconName, 14) : null),
        t.label),
      h('div', { class: 'kpi-value', title: t.exact !== undefined ? money(t.exact) : null }, t.value),
      h('div', { class: 'kpi-sub' }, t.sub || ' ')))); // keep the line while loading
  }

  // ---------- Filter chips (built once, so keyboard focus survives refreshes) ----------

  function buildChips() {
    const box = document.getElementById('filters');
    for (const f of FILTERS) {
      const countEl = h('span', { class: 'count' });
      chips[f.value] = { button: h('button', { class: 'chip', type: 'button', onclick: () => setFilter(f.value) }, f.label, countEl), countEl };
      box.append(chips[f.value].button);
    }
    updateChips({});
  }

  // The chips count what the run list shows (every epoch, from stats.listed); the KPI tiles
  // above count only the runs since the last reset.
  function updateChips(stats) {
    const src = stats.listed || stats;
    for (const f of FILTERS) {
      const chip = chips[f.value];
      chip.button.setAttribute('aria-pressed', String(f.value === status));
      chip.countEl.textContent = src[f.stat] === undefined ? '' : count(src[f.stat]);
    }
  }

  function setFilter(value) {
    if (value === status) return;
    status = value;
    shown = ''; // always draw the answer for the new filter
    history.replaceState(null, '', href('/dashboard', { status: value }));
    updateChips({});
    document.getElementById('runs-body').classList.add('is-refreshing'); // keep old rows, dimmed
    refresh();
  }

  // ---------- Runs table ----------

  // What a person did with a held invoice (only runs the rules held have a review).
  function reviewCell(state) {
    return state ? reviewTag(state, true) : h('span', { class: 'muted' }, '—');
  }

  function headline(run) {
    const text = run.headline || (run.status === 'running' ? 'Running…' : run.status === 'error' ? 'Stopped with an error' : '—');
    return h('span', { title: run.headline || '' }, text);
  }

  const runLink = (run) => href(`/runs/${encodeURIComponent(run.id)}`);
  // Checked against the ledger as it was before the last "Reset demo data".
  const beforeReset = (r) => epoch !== null && epoch !== undefined && r.epoch !== null && r.epoch < epoch;

  // Run number with its time underneath.
  function runCell(r) {
    return [
      h('a', { href: runLink(r) }, `#${r.id}`),
      beforeReset(r) ? h('span', { class: 'tag', title: 'Run before the last demo data reset' }, 'Before reset') : null,
      h('div', { class: 'cell-sub', title: fullDateTime(r.created_at) }, dateTime(r.created_at)),
    ];
  }

  // The status pill, which shows how a review ended ("Approved on review"). On a phone
  // (no Review column) a review closed by a reset, which the pill can't show, is tagged under it.
  function statusCell(r) {
    const closed = r.review_status === 'closed_by_reset';
    return [runPill(r), closed ? h('div', { class: 'show-sm' }, reviewTag(r.review_status, false)) : null];
  }

  // Vendor on top; invoice number and file name underneath. When no vendor was read
  // (a scan without AI, a file that isn't a PDF) the file name is the main line.
  function invoiceCell(r) {
    const main = r.vendor || r.file_name || '—';
    const number = r.invoice_number || (r.vendor && r.status === 'done' ? 'No invoice number' : null);
    const sub = [number, r.vendor ? r.file_name : null].filter(Boolean).join(' · ');
    return [
      h('span', { class: 'cell-main', title: main }, main),
      sub ? h('span', { class: 'cell-sub', title: sub }, sub) : null,
    ];
  }

  const COLUMNS = [
    { label: 'Run', cls: 'cell-run', value: runCell },
    { label: 'Invoice', cls: 'cell-invoice', value: invoiceCell },
    { label: 'PO', cls: 'nowrap', hide: 'sm', value: (r) => r.po_number || '—' },
    { label: 'Amount', num: true, cls: 'cell-amount', value: (r) => money(r.amount) },
    { label: 'Status', cls: 'cell-status', value: statusCell },
    { label: 'Headline', cls: 'cell-headline', hide: 'md', value: headline },
    { label: 'Review', hide: 'sm', value: (r) => reviewCell(r.review_status) },
  ];

  function renderRuns(runs) {
    const body = document.getElementById('runs-body');
    body.classList.remove('is-refreshing');
    if (!runs.length) {
      const filter = FILTERS.find((f) => f.value === status);
      fill(body, status
        ? emptyState({ title: `No ${filter.label.toLowerCase()} runs`, text: 'Choose another filter, or run more invoices.' })
        : emptyState({
          title: 'No runs yet',
          text: 'Run a sample invoice or upload a PDF. Each run shows up here with its decision.',
          action: h('a', { class: 'btn btn-primary', href: href('/') }, icon('play', 11), 'Run an invoice'),
        }));
      return;
    }
    fill(body, dataTable(COLUMNS, runs, {
      className: 'runs-table',
      caption: 'Runs, newest first',
      rowClass: (run) => (beforeReset(run) ? 'is-old' : null),
      // The whole row opens the run; the "#id" link is there for keyboard and new-tab use.
      onRowClick: (run, event) => { if (!event.target.closest('a')) location.href = runLink(run); },
    }));
  }

  function showLoadError(err) {
    document.getElementById('runs-body').classList.remove('is-refreshing');
    fill(document.getElementById('runs-body'), h('div', { class: 'card-pad' },
      alertBox('error', "Couldn't load runs", `${err.message} Retrying every 5 seconds.`,
        h('button', { class: 'btn btn-sm', type: 'button', onclick: refresh }, 'Retry now'))));
    setLive(false, 'Not connected');
  }
})();
