/* Data page (/data): the purchase orders, ledger and vendors the rules check against,
   plus the "Reset demo data" button. */
(function () {
  'use strict';
  const {
    h, fill, icon, api, href, money, qty, day, month, dateTime, fullDateTime, humanize, plural,
    dataTable, kv, meter, poStatusPill, emptyState, alertBox, loadingLine, toast,
  } = App;

  App.ready.then(() => {
    setupReset();
    load();
  });

  async function load() {
    const root = document.getElementById('data-root');
    if (!root.firstChild) fill(root, h('section', { class: 'card' }, loadingLine('Loading reference data…')));
    try {
      render((await api('/api/data')) || {});
    } catch (err) {
      fill(root, h('section', { class: 'card card-pad' }, alertBox('error', "Couldn't load the reference data", err.message,
        h('button', { class: 'btn btn-sm', type: 'button', onclick: load }, 'Retry'))));
    }
  }

  function render(data) {
    const vendors = data.vendors || [];
    const pos = data.purchase_orders || [];
    const ledger = data.ledger || [];
    const names = Object.fromEntries(vendors.map((v) => [v.id, v.name]));
    const vendorName = (id, fallback) => names[id] || fallback || id || '—';

    const meta = document.getElementById('data-meta');
    meta.textContent = `Demo epoch ${data.epoch ?? '—'} · ${data.last_reset_at ? `last reset ${dateTime(data.last_reset_at)}` : 'never reset'}`;
    meta.title = data.last_reset_at
      ? `Each reset starts a new epoch. Last reset: ${fullDateTime(data.last_reset_at)}`
      : 'Each reset starts a new epoch.';

    fill(document.getElementById('data-root'),
      sectionTitle('Purchase orders', `${plural(pos.length, 'PO')} · amounts are net of tax · open one to see its lines`),
      h('section', { class: 'card', 'aria-label': 'Purchase orders' },
        pos.length ? pos.map((po) => poItem(po, vendorName(po.vendor_id, po.vendor_name))) : emptyState({ title: 'No purchase orders' })),
      sectionTitle('Ledger', 'Invoices posted so far, newest first: the opening balance plus everything approved since'),
      h('section', { class: 'card' },
        ledger.length ? ledgerTable(ledger, vendorName) : emptyState({ iconName: 'database', title: 'The ledger is empty' })),
      sectionTitle('Approved vendors', 'An invoice from anyone else is held for procurement'),
      h('section', { class: 'card' },
        vendors.length ? vendorsTable(vendors) : emptyState({ title: 'No approved vendors' })));
  }

  function sectionTitle(title, sub) {
    return h('div', { class: 'section-title' }, h('h2', null, title), h('span', { class: 'card-sub' }, sub));
  }

  // One purchase order as an expandable row: summary with a billed bar, lines inside.
  function poItem(po, vendorName) {
    const lines = po.lines || [];
    const closed = po.status === 'closed';
    return h('details', { class: 'po' },
      h('summary', null,
        h('span', { class: 'po-chev', 'aria-hidden': 'true' }, icon('chevronRight', 16)),
        h('span', { class: 'po-number' }, po.number),
        h('span', { class: 'po-what' },
          h('span', { class: 'po-vendor' }, vendorName, po.recurring ? h('span', { class: 'tag' }, 'Monthly') : null),
          h('span', { class: 'po-desc', title: po.description || '' }, po.description || '')),
        h('span', { class: 'po-status' }, poStatusPill(po.status)),
        h('span', { class: 'po-billed' },
          meter(po.billed_value, po.total, closed),
          h('span', null, `${money(po.billed_value || '0')} billed of ${money(po.total)}`)),
        h('span', { class: 'po-left' }, money(po.remaining_value), h('small', null, 'left'))),
      h('div', { class: 'po-body' },
        kv([
          ['Buyer', po.buyer || null],
          ['PO date', po.date ? day(po.date) : null],
          ['Type', po.recurring ? `Monthly, ${month(po.period_start)} to ${month(po.period_end)}` : 'One-off order'],
          ['Vendor ID', po.vendor_id || null],
        ]),
        lines.length ? dataTable([
          { label: 'Line', value: (l) => String(l.line ?? '—') },
          { label: 'Description', value: (l) => l.description || '—' },
          { label: 'Unit', hide: 'sm', value: unitText },
          { label: 'Ordered', num: true, value: (l) => qty(l.qty) },
          { label: 'Unit price', num: true, value: (l) => money(l.unit_price) },
          { label: 'Billed', num: true, value: (l) => qty(l.billed_qty) },
          { label: 'Remaining', num: true, value: (l) => qty(l.remaining_qty) },
        ], lines, { caption: `Lines of ${po.number}` }) : null));
  }

  // "lot (lump sum)"; a unit that already says "lump sum" is shown as it is.
  function unitText(line) {
    const unit = line.unit || (line.lump_sum ? 'lot' : '—');
    return line.lump_sum && !/lump sum/i.test(unit) ? `${unit} (lump sum)` : unit;
  }

  function sourceCell(row) {
    if (row.source === 'opening') return h('span', { class: 'muted' }, 'Opening balance');
    if (row.run_id) {
      return h('a', { href: href(`/runs/${encodeURIComponent(row.run_id)}`) },
        row.source === 'review' ? `Review of run #${row.run_id}` : `Run #${row.run_id}`);
    }
    return row.source ? humanize(row.source) : '—';
  }

  function ledgerTable(rows, vendorName) {
    const newestFirst = rows.slice().sort((a, b) => (Number(b.id) || 0) - (Number(a.id) || 0));
    return dataTable([
      {
        label: 'Invoice #',
        cls: 'nowrap cell-inv',
        // a deposit is billed up front and later deducted on the final invoice
        value: (r) => [h('strong', null, r.invoice_number || '—'), r.kind === 'deposit' ? h('span', { class: 'tag' }, 'Deposit') : null],
      },
      { label: 'Vendor', cls: 'cell-vendor', value: (r) => vendorName(r.vendor_id, r.vendor_name || r.vendor) },
      { label: 'PO', cls: 'nowrap cell-po', value: (r) => r.po_number || '—' },
      { label: 'Invoice date', cls: 'nowrap', hide: 'sm', value: (r) => day(r.invoice_date) },
      { label: 'Service month', cls: 'nowrap cell-month', hide: 'md', value: (r) => (r.service_month ? month(r.service_month) : '—') },
      { label: 'Payable', num: true, cls: 'cell-pay', value: (r) => money(r.amount_payable) },
      { label: 'Tax', num: true, hide: 'sm', value: (r) => money(r.tax_amount) },
      { label: 'Price drift', num: true, cls: 'cell-drift', hide: 'md', value: (r) => money(r.price_drift) },
      { label: 'Source', cls: 'nowrap cell-source', value: sourceCell },
      // Wraps rather than widening the table; on a phone each entry stacks and the note shows.
      { label: 'Note', cls: 'cell-note', hide: 'md', value: (r) => r.note || '—' },
    ], newestFirst, { caption: 'Ledger entries, newest first', className: 'ledger-table' });
  }

  function vendorsTable(vendors) {
    return dataTable([
      { label: 'ID', cls: 'nowrap', value: (v) => h('span', { class: 'mono' }, v.id || '—') },
      { label: 'Name', value: (v) => h('strong', null, v.name || '—') },
      { label: 'Also known as', value: (v) => (Array.isArray(v.aliases) && v.aliases.length ? v.aliases.join(', ') : '—') },
      { label: 'City', hide: 'sm', value: (v) => v.city || '—' },
      { label: 'Terms', cls: 'nowrap', value: (v) => v.terms || '—' },
      { label: 'Category', hide: 'sm', value: (v) => v.category || '—' },
    ], vendors, { caption: 'Approved vendors' });
  }

  // ---------- Reset ----------

  function setupReset() {
    const dialog = document.getElementById('reset-dialog');
    const confirmButton = document.getElementById('reset-confirm');
    document.getElementById('reset-open').addEventListener('click', () => {
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else if (window.confirm('Reset demo data? Restores POs and the ledger to the starting state. Run history is kept.')) reset();
    });
    document.getElementById('reset-cancel').addEventListener('click', () => dialog.close());
    confirmButton.addEventListener('click', async () => {
      confirmButton.disabled = true;
      await reset();
      confirmButton.disabled = false;
      dialog.close();
    });
  }

  async function reset() {
    try {
      const res = await api('/api/reset', { method: 'POST' });
      toast(res && res.epoch !== undefined ? `Demo data reset. Epoch ${res.epoch} has started.` : 'Demo data reset.');
      await load();
    } catch (err) {
      toast(`Reset failed: ${err.message}`, 'error');
    }
  }
})();
