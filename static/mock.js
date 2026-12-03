/* Mock API for ?mock=1: realistic fake runs and reference data, shaped exactly like the
   real API, so every page can be checked without the backend. app.js loads this file
   only when the address has ?mock=1; normal use never touches it.
   Extra switches: &reader=text (no-AI mode), &empty=1 (no run history),
   &down=1 (every request fails, to see the error states). */
(function () {
  'use strict';

  const params = new URLSearchParams(location.search);
  const AI = params.get('reader') !== 'text';
  const NOT_CHECKED = ['Goods or services received (no delivery records in this demo)', 'Bank details (payment runs in another system)'];
  const iso = (ms) => new Date(ms).toISOString();
  const minutesAgo = (m) => Date.now() - m * 60000;
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const f = (code, severity, message, owner = null, next_step = null) => ({ code, severity, message, owner, next_step });
  const SKIPPED = 'Skipped: an earlier stage already rejected this document.';

  // ---------- reference data (copied from app/seed.py) ----------

  const VENDORS = [
    { id: 'V-1001', name: 'Ashlow Print Co.', aliases: ['Ashlow Print', 'Ashlow Printing'], city: 'Round Rock, TX', terms: 'Net 30', category: 'Printing' },
    { id: 'V-1002', name: 'Corwin Supply Co.', aliases: ['Corwin Supply'], city: 'Dallas, TX', terms: 'Net 30', category: 'Packaging' },
    { id: 'V-1003', name: 'Tarn & Vale Interiors LLC', aliases: ['Tarn & Vale Interiors', 'Tarn and Vale Interiors', 'Tarn & Vale'], city: 'Austin, TX', terms: 'Net 15', category: 'Office fit-out' },
    { id: 'V-1004', name: 'Merrow Facilities Services', aliases: ['Merrow Facilities'], city: 'San Marcos, TX', terms: 'Net 30', category: 'Cleaning' },
    { id: 'V-1005', name: 'Quillon Components Inc.', aliases: ['Quillon Components'], city: 'Houston, TX', terms: 'Net 45', category: 'Store fixtures' },
    { id: 'V-1006', name: 'Brannock Packaging Ltd', aliases: ['Brannock Packaging'], city: 'Fort Worth, TX', terms: 'Net 30', category: 'Packaging' },
    { id: 'V-1007', name: 'Tilworth Logistics LLC', aliases: ['Tilworth Logistics'], city: 'Dallas, TX', terms: 'Net 15', category: 'Freight' },
  ];
  const BOX = 'Corrugated shipping box 18x18x16, double wall (bundle of 25)';
  const line = (n, description, unit, qty, unit_price, lump_sum = false) => ({ line: n, description, unit, qty, unit_price, lump_sum });
  const po = (number, vendor_id, date, status, buyer, description, lines, extra = {}) =>
    ({ number, vendor_id, date, status, buyer, description, recurring: false, ...extra, lines });
  const POS = [
    po('PO-8812', 'V-1001', '2026-10-20', 'open', 'Dana Reyes (Marketing)', 'Holiday in-store print run', [
      line(1, 'Tri-fold brochure, A4, 150gsm gloss', 'each', '400', '6.50'),
      line(2, 'Poster, A2, 200gsm matte', 'each', '120', '14.00'),
      line(3, 'Delivery to Austin stores', 'lot', '1', '180.00', true)]),
    po('PO-5107', 'V-1002', '2026-10-28', 'open', 'Sam Okafor (Warehouse)', 'Shipping boxes, Dallas DC', [line(1, BOX, 'bundle', '100', '100.00')]),
    po('PO-5112', 'V-1002', '2026-10-30', 'open', 'Sam Okafor (Warehouse)', 'Shipping boxes, San Antonio DC', [line(1, BOX, 'bundle', '100', '100.00')]),
    po('PO-4418', 'V-1003', '2026-09-15', 'open', 'Priya Nair (Facilities)', '3rd floor office fit-out, Austin HQ (quote TV-Q-0917). Terms: 30% deposit on signing, balance on completion.',
      [line(1, 'Office fit-out, 3rd floor, Austin HQ (quote TV-Q-0917)', 'lump sum', '1', '24000.00', true)]),
    po('PO-3301', 'V-1004', '2026-09-25', 'open', 'Priya Nair (Facilities)', 'Monthly facility cleaning, Austin HQ, Oct 2026 to Sep 2027',
      [line(1, 'Monthly facility cleaning, Austin HQ', 'month', '12', '4500.00')], { recurring: true, period_start: '2026-10', period_end: '2027-09' }),
    po('PO-2207', 'V-1005', '2026-10-05', 'open', 'Sam Okafor (Warehouse)', 'Steel shelf brackets for store refits', [line(1, 'Shelf bracket, steel, 12 in', 'each', '600', '30.00')]),
    po('PO-7731', 'V-1006', '2026-10-12', 'open', 'Dana Reyes (Marketing)', 'Holiday gift boxes', [line(1, 'Retail gift box, kraft, medium', 'each', '3000', '6.15')]),
    po('PO-6035', 'V-1007', '2026-10-30', 'open', 'Sam Okafor (Warehouse)', 'November store replenishment freight', [line(1, 'Freight, Dallas DC to Austin stores (November)', 'lot', '1', '2790.00', true)]),
    po('PO-1189', 'V-1002', '2026-08-04', 'closed', 'Sam Okafor (Warehouse)', 'Packing tape', [line(1, 'Packing tape, 48mm x 100m (case of 36)', 'case', '20', '62.00')]),
  ];

  const posting = (id, vendor_id, invoice_number, po_number, invoice_date, service_month, kind, amount_payable, tax_amount, price_drift, allocations, source, run_id, note) => ({
    id, vendor_id, invoice_number, invoice_number_norm: invoice_number.replace(/[^A-Za-z0-9]/g, '').toUpperCase(), po_number, invoice_date,
    service_month, kind, amount_payable, tax_amount, price_drift, allocations, source, run_id, note, posted_at: iso(minutesAgo(run_id ? 60 - run_id * 3 : 90)),
  });
  const alloc = (n, qty, value) => ({ line: n, qty, value });
  const OPENING = [
    posting(1, 'V-1003', 'TV-2071', 'PO-4418', '2026-09-18', null, 'deposit', '7200.00', '0.00', '0.00', [alloc(1, '0.3', '7200.00')], 'opening', null, '30% deposit on signing'),
    posting(2, 'V-1004', 'MF-1160', 'PO-3301', '2026-11-02', '2026-10', 'invoice', '4500.00', '0.00', '0.00', [alloc(1, '1', '4500.00')], 'opening', null, 'Cleaning, October 2026'),
    posting(3, 'V-1005', 'QC-881', 'PO-2207', '2026-10-20', null, 'invoice', '6495.00', '495.00', '0.00', [alloc(1, '200', '6000.00')], 'opening', null, 'First 200 brackets'),
    posting(4, 'V-1006', 'BP-5502', 'PO-7731', '2026-10-25', null, 'invoice', '6657.38', '507.38', '0.00', [alloc(1, '1000', '6150.00')], 'opening', null, 'First 1,000 gift boxes'),
    posting(5, 'V-1002', 'CS-6610', 'PO-1189', '2026-08-20', null, 'invoice', '1342.30', '102.30', '0.00', [alloc(1, '20', '1240.00')], 'opening', null, 'Packing tape, PO closed'),
  ];
  const AFTER_DEMO = [ // what the history below would have posted
    posting(6, 'V-1001', 'INV-30418', 'PO-8812', '2026-11-12', null, 'invoice', '4827.95', '367.95', '0.00',
      [alloc(1, '400', '2600.00'), alloc(2, '120', '1680.00'), alloc(3, '1', '180.00')], 'run', 1, 'Matches PO-8812 line by line.'),
    posting(7, 'V-1002', 'CS-7702', 'PO-5107', '2026-11-18', null, 'invoice', '10240.00', '0.00', '0.00', [alloc(1, '100', '10000.00')], 'review', 3,
      'Approved by Dana Reyes: Buyer confirmed the rush fee by email; PO amended.'),
    posting(8, 'V-1002', 'CS-7731', 'PO-5112', '2026-11-20', null, 'invoice', '10240.00', '0.00', '240.00', [alloc(1, '100', '10000.00')], 'run', 4, 'Matches PO-5112, with a price difference inside the tolerance.'),
    posting(9, 'V-1003', 'TV-2144', 'PO-4418', '2026-11-26', null, 'invoice', '16800.00', '0.00', '0.00', [alloc(1, '0.7', '16800.00')], 'run', 6, 'Matches PO-4418 line by line.'),
    posting(10, 'V-1004', 'MF-1187', 'PO-3301', '2026-12-01', '2026-11', 'invoice', '4500.00', '0.00', '0.00', [alloc(1, '1', '4500.00')], 'run', 8, 'Matches PO-3301 line by line.'),
  ];

  let ledger = params.get('empty') === '1' ? clone(OPENING) : clone([...OPENING, ...AFTER_DEMO]);
  let epoch = 1;
  let lastReset = null;

  const vendorById = (id) => VENDORS.find((v) => v.id === id);
  const trim = (n) => String(Math.round(n * 10000) / 10000);

  // A PO with billed and remaining amounts worked out from the ledger (like checks.po_balance).
  function poView(order, rows) {
    const used = rows.filter((r) => r.po_number === order.number).flatMap((r) => r.allocations);
    let total = 0;
    let billed = 0;
    const lines = order.lines.map((l) => {
      const mine = used.filter((a) => a.line === l.line);
      const billedQty = mine.reduce((s, a) => s + Number(a.qty), 0);
      const billedValue = mine.reduce((s, a) => s + Number(a.value), 0);
      const value = Number(l.qty) * Number(l.unit_price);
      total += value;
      billed += billedValue;
      return { ...l, value: value.toFixed(2), billed_qty: trim(billedQty), billed_value: billedValue.toFixed(2),
        remaining_qty: trim(Number(l.qty) - billedQty), remaining_value: (value - billedValue).toFixed(2) };
    });
    return { ...order, vendor_name: vendorById(order.vendor_id).name, total: total.toFixed(2), billed_value: billed.toFixed(2),
      remaining_value: (total - billed).toFixed(2), lines };
  }

  // ---------- scenarios: one finished run each ----------

  const BILL_TO = 'Pellwood Home Goods, Inc.\nAttn: Accounts Payable\n2200 Harbor Point Rd, Suite 400\nAustin, TX 78701';
  const invoice = (fields) => ({
    document_type: 'invoice', vendor_name: null, vendor_address: null, bill_to: BILL_TO, invoice_number: null, invoice_date: null,
    due_date: null, po_number: null, service_period_text: null, service_month: null, currency: 'USD', lines: [], subtotal: null,
    tax_amount: null, total: null, deposit_applied: null, deposit_reference: null, amount_due: null, unreadable_fields: [], reader_notes: null,
    ...fields,
  });
  const item = (description, quantity, unit_price, amount) => ({ description, quantity, unit_price, amount });

  const receive = (kind, size, sha) => ({
    key: 'receive', result: 'ok', ms: 38,
    summary: `PDF opened: 1 page, ${kind === 'scan' ? 'scanned image, no text layer' : 'text layer on every page'}.`,
    details: { sha256: sha, size, pages: 1, page_kinds: [kind] },
  });
  const read = (inv, fields, ms) => ({
    key: 'read', result: 'ok', ms: AI ? ms : 36,
    summary: `${AI ? 'Claude Opus 5.5' : 'Text parser'} read ${fields} fields and ${inv.lines.length} line item${inv.lines.length === 1 ? '' : 's'}.`,
    details: AI
      ? { invoice: inv, reader: 'ai', label: 'Claude Opus 5.5', model: 'claude-opus-5-5', duration_ms: ms - 30, usage: { input_tokens: 3184, output_tokens: 612 }, raw: '{...}' }
      : { invoice: inv, reader: 'text', label: 'Text parser', model: null, duration_ms: 31, usage: null, raw: '...' },
  });
  const checksList = (textLayer) => [
    { name: 'It is an invoice', ok: true, detail: 'invoice' },
    { name: 'Vendor, invoice number, total and lines found', ok: true, detail: '' },
    { name: 'Lines, subtotal, tax and total add up', ok: true, detail: '' },
    { name: 'Invoice number and total found in the PDF text', ok: textLayer ? true : null, detail: textLayer ? '' : 'scanned image: no text layer' },
  ];
  const verifyOk = (total) => ({
    key: 'verify', result: 'ok', ms: 3, summary: 'Fields complete, the numbers add up, and the values match the PDF text.',
    details: { checks: checksList(true), lines_total: total, subtotal_used: total },
  });
  const vendorOk = (id) => {
    const v = vendorById(id);
    return { key: 'vendor', result: 'ok', ms: 2, summary: `${v.name} (${v.id}) is an approved vendor · ${v.category} · ${v.terms}.`, details: { vendor: v, printed_name: v.name, matched_on: v.name } };
  };
  const poOk = (number) => {
    const order = POS.find((p) => p.number === number);
    return { key: 'po', result: 'ok', ms: 5, summary: `${number} · ${order.description} · open · buyer ${order.buyer}.`,
      details: { printed: number, po_number: number, inferred: false, po: poView(order, OPENING) } };
  };
  const noDuplicate = (vendor, posted) => ({
    key: 'duplicates', result: 'ok', ms: 4, summary: `No duplicate: checked ${posted} posted invoice${posted === 1 ? '' : 's'} and 0 open reviews from ${vendor}.`,
    details: { posted_checked: posted, reviews_checked: 0, same_file_runs: [] },
  });
  const skipped = (key) => ({ key, result: 'skipped', summary: SKIPPED });
  const tolerance = (limit) => ({ limit, used_before: '0', allowed: limit, drift: '0' });
  const decisionBase = (inv, vendorId, po_number) => ({
    currency: 'USD', vendor: vendorById(vendorId).name, vendor_id: vendorId, invoice_number: inv.invoice_number,
    invoice_date: inv.invoice_date, service_month: inv.service_month, po_number, po_inferred: false,
    other_findings: [], notes: [], not_checked: NOT_CHECKED, posted: false,
  });

  const ASHLOW = invoice({
    vendor_name: 'Ashlow Print Co.', vendor_address: '418 Commerce Blvd\nRound Rock, TX 78664', invoice_number: 'INV-30418',
    invoice_date: '2026-11-12', due_date: '2026-12-12', po_number: 'PO-8812',
    lines: [item('Tri-fold brochure, A4, 150gsm gloss', '400', '6.50', '2600.00'), item('Poster, A2, 200gsm matte', '120', '14.00', '1680.00'),
      item('Delivery to Austin stores', '1', '180.00', '180.00')],
    subtotal: '4460.00', tax_amount: '367.95', total: '4827.95', amount_due: '4827.95',
  });
  const TAX = f('sales_tax', 'note', 'Sales tax $367.95 billed separately (8.25% of $4,460.00); PO amounts are net of tax.');

  function approved() {
    const matched = (n, description, qty, price, amount, before, lump = false) => ({
      description, po_line: n, po_description: description, lump_sum: lump, qty, unit_price: price, po_price: price,
      amount, value: amount, drift: '0.00', score: 1, remaining_before: before, remaining_after: lump ? '0.00' : '0' });
    return {
      file_name: 'Ashlow_Print_Invoice_INV-30418.pdf', extracted: ASHLOW, actions: [],
      stages: [
        receive('text', 48211, '9f2c6a1d0be4e7c35b1f08a2d6e9c4b7a1f3e5d7c9b2a4f6e8d0c1b3a5f7e9d2'),
        read(ASHLOW, 14, 3600),
        verifyOk('4460.00'),
        vendorOk('V-1001'),
        poOk('PO-8812'),
        noDuplicate('Ashlow Print Co.', 0),
        {
          key: 'amounts', result: 'note', ms: 7, summary: '3 lines match PO-8812; uses $4,460.00 of the $4,460.00 left.', findings: [TAX],
          details: {
            po_number: 'PO-8812', inferred: false,
            lines: [matched(1, 'Tri-fold brochure, A4, 150gsm gloss', '400', '6.50', '2600.00', '400'),
              matched(2, 'Poster, A2, 200gsm matte', '120', '14.00', '1680.00', '120'),
              matched(3, 'Delivery to Austin stores', '1', '180.00', '180.00', '180.00', true)],
            po_total: '4460.00', billed_before: '0', remaining_before: '4460.00', net_value: '4460.00', remaining_after: '0.00',
            deposit_applied: '0', tax_amount: '367.95', tolerance: tolerance('133.80'),
            proposed_posting: { allocations: [alloc(1, '400', '2600.00'), alloc(2, '120', '1680.00'), alloc(3, '1', '180.00')], price_drift: '0', net_value: '4460.00' },
          },
        },
        { key: 'decision', result: 'ok', ms: 19, summary: 'Matches PO-8812 line by line.', details: { ledger_id: 6 } },
      ],
      decision: {
        ...decisionBase(ASHLOW, 'V-1001', 'PO-8812'), status: 'approved', code: null, headline: 'Matches PO-8812 line by line.',
        reason: TAX.message, owner: 'AP clerk', next_step: 'Include it in the next payment run (payment happens in another system).',
        amount: '4827.95', notes: [TAX], posted: true,
      },
    };
  }

  // The same Ashlow file again: rejected as already processed.
  function dupExact() {
    const sc = approved();
    const dup = f('duplicate_exact', 'reject', 'Already processed: INV-30418 was approved in run #1.', 'AP clerk', "Don't pay it again. Tell the vendor it was already processed.");
    const same = f('same_file', 'note', 'This exact file was run before (run #1).');
    sc.stages[5] = {
      key: 'duplicates', result: 'reject', ms: 4, summary: dup.message, findings: [dup, same],
      details: {
        posted_checked: 1, reviews_checked: 0, same_file_runs: [1],
        matched: { id: 6, run_id: 1, source: 'run', invoice_number: 'INV-30418', invoice_date: '2026-11-12', po_number: 'PO-8812', amount_payable: '4827.95' },
        compare: [
          { field: 'Invoice number', this: 'INV-30418', other: 'INV-30418' },
          { field: 'Invoice date', this: '2026-11-12', other: '2026-11-12' },
          { field: 'PO', this: 'PO-8812', other: 'PO-8812' },
          { field: 'Service month', this: null, other: null },
          { field: 'Amount', this: '$4,827.95', other: '$4,827.95' },
          { field: 'Status', this: 'This invoice', other: 'Approved in run #1' }],
      },
    };
    sc.stages[6] = skipped('amounts');
    sc.stages[7] = { key: 'decision', result: 'reject', ms: 16, summary: dup.message, details: { ledger_id: null } };
    sc.decision = { ...sc.decision, status: 'rejected', code: 'duplicate_exact', headline: dup.message,
      reason: 'Each invoice number from a vendor is paid once.', next_step: dup.next_step, notes: [same], posted: false };
    return sc;
  }

  const CORWIN = invoice({
    vendor_name: 'Corwin Supply Co.', vendor_address: '1450 Industrial Pkwy\nDallas, TX 75207', invoice_number: 'CS-7702',
    invoice_date: '2026-11-18', po_number: 'PO-5107',
    lines: [item(BOX, '100', '100.00', '10000.00'), item('Expedite fee - rush production and dispatch', '1', '240.00', '240.00')],
    subtotal: '10240.00', tax_amount: '0.00', total: '10240.00',
  });

  function charge() {
    const fee = f('charge_not_on_po', 'hold',
      "Expedite fee - rush production and dispatch ($240.00) isn't on PO-5107. Tolerance covers small price changes, not charges nobody ordered.",
      'Buyer', 'Ask the buyer (Sam Okafor) if it was agreed. If yes, amend the PO; if not, ask the vendor to reissue without it.');
    return {
      file_name: 'CS-7702.pdf', extracted: CORWIN, actions: ['approve', 'reject'],
      stages: [
        receive('text', 39120, 'c41b7e09a2d35f6c8b1e4a7d0c3f9e2b5a8d1c4f7e0b3a6d9c2f5e8b1a4d7c0e'),
        read(CORWIN, 11, 4100),
        verifyOk('10240.00'),
        vendorOk('V-1002'),
        poOk('PO-5107'),
        noDuplicate('Corwin Supply Co.', 1),
        {
          key: 'amounts', result: 'hold', ms: 9, summary: fee.message, findings: [fee],
          details: {
            po_number: 'PO-5107', inferred: false,
            lines: [
              { description: BOX, po_line: 1, po_description: BOX, lump_sum: false, qty: '100', unit_price: '100.00', po_price: '100.00',
                amount: '10000.00', value: '10000.00', drift: '0.00', score: 1, remaining_before: '100', remaining_after: '0' },
              { description: 'Expedite fee - rush production and dispatch', po_line: null, amount: '240.00', score: 0.21 }],
            po_total: '10000.00', billed_before: '0', remaining_before: '10000.00', net_value: '10000.00', remaining_after: '0.00',
            deposit_applied: '0', tax_amount: '0', tolerance: tolerance('250.00'),
            proposed_posting: { allocations: [alloc(1, '100', '10000.00')], price_drift: '0', net_value: '10000.00' },
          },
        },
        { key: 'decision', result: 'hold', ms: 17, summary: fee.message, details: { ledger_id: null } },
      ],
      decision: {
        ...decisionBase(CORWIN, 'V-1002', 'PO-5107'), status: 'needs_review', code: 'charge_not_on_po', headline: fee.message,
        reason: 'Every charge must be on the PO; the price tolerance never covers new charges.', owner: fee.owner, next_step: fee.next_step,
        amount: '10240.00',
      },
    };
  }

  const MERROW = invoice({
    vendor_name: 'Merrow Facilities Services', vendor_address: '310 Aquarena Springs Dr\nSan Marcos, TX 78666', invoice_number: 'MF-1179',
    invoice_date: '2026-11-25', po_number: 'PO-3301', service_period_text: 'October 2026', service_month: '2026-10',
    lines: [item('Facility cleaning, Austin HQ - October 2026', '1', '4500.00', '4500.00')], subtotal: '4500.00', tax_amount: '0.00', total: '4500.00',
  });

  function duplicate() {
    const dup = f('duplicate_possible', 'hold', 'Second bill for October 2026: MF-1160 ($4,500.00, already approved) covers the same month on PO-3301.',
      'AP clerk', "Compare the two side by side. If it's a re-send, reject it and tell the vendor.");
    const scan = f('not_cross_checked', 'note', 'Scanned image: values could not be cross-checked against a text layer; arithmetic checks still applied.');
    return {
      file_name: 'scan_20261126_093214.pdf', extracted: MERROW, actions: ['approve', 'reject'],
      stages: [
        receive('scan', 412877, '5e8d1c4f7a0b3e6d9c2f5a8b1e4d7c0f3a6e9b2d5c8f1a4e7b0d3c6f9a2e5b8d'),
        read(MERROW, 13, 5200),
        { key: 'verify', result: 'note', ms: 3, summary: 'Fields complete and the numbers add up.', findings: [scan],
          details: { checks: checksList(false), lines_total: '4500.00', subtotal_used: '4500.00' } },
        vendorOk('V-1004'),
        poOk('PO-3301'),
        {
          key: 'duplicates', result: 'hold', ms: 5, summary: dup.message, findings: [dup],
          details: {
            posted_checked: 1, reviews_checked: 0, same_file_runs: [],
            matched: { id: 2, source: 'opening', invoice_number: 'MF-1160', invoice_date: '2026-11-02', po_number: 'PO-3301', service_month: '2026-10', amount_payable: '4500.00' },
            compare: [
              { field: 'Invoice number', this: 'MF-1179', other: 'MF-1160' },
              { field: 'Invoice date', this: '2026-11-25', other: '2026-11-02' },
              { field: 'PO', this: 'PO-3301', other: 'PO-3301' },
              { field: 'Service month', this: '2026-10', other: '2026-10' },
              { field: 'Amount', this: '$4,500.00', other: '$4,500.00' },
              { field: 'Status', this: 'This invoice', other: 'Posted before this demo began' }],
          },
        },
        {
          key: 'amounts', result: 'ok', ms: 6, summary: '1 line matches PO-3301; uses $4,500.00 of the $49,500.00 left.',
          details: {
            po_number: 'PO-3301', inferred: false,
            lines: [{ description: 'Facility cleaning, Austin HQ - October 2026', po_line: 1, po_description: 'Monthly facility cleaning, Austin HQ',
              lump_sum: false, qty: '1', unit_price: '4500.00', po_price: '4500.00', amount: '4500.00', value: '4500.00', drift: '0.00',
              score: 0.71, remaining_before: '11', remaining_after: '10' }],
            po_total: '54000.00', billed_before: '4500.00', remaining_before: '49500.00', net_value: '4500.00', remaining_after: '45000.00',
            deposit_applied: '0', tax_amount: '0', tolerance: tolerance('250.00'),
            proposed_posting: { allocations: [alloc(1, '1', '4500.00')], price_drift: '0', net_value: '4500.00' },
          },
        },
        { key: 'decision', result: 'hold', ms: 15, summary: dup.message, details: { ledger_id: null } },
      ],
      decision: {
        ...decisionBase(MERROW, 'V-1004', 'PO-3301'), status: 'needs_review', code: 'duplicate_possible', headline: dup.message,
        reason: "A monthly PO is billed once per month, and a one-off PO isn't billed the same amount twice.", owner: dup.owner,
        next_step: dup.next_step, amount: '4500.00', notes: [scan],
      },
    };
  }

  const STATEMENT = invoice({ document_type: 'statement', vendor_name: 'Corwin Supply Co.', vendor_address: '1450 Industrial Pkwy\nDallas, TX 75207', invoice_date: '2026-11-30', total: '20480.00' });

  function statement() {
    const notInvoice = f('not_invoice', 'reject', "This is a statement of account, not an invoice — there's nothing to pay from it.", 'AP clerk', "Don't pay. File it with the vendor's records.");
    return {
      file_name: 'Corwin_Statement_Nov2026.pdf', extracted: STATEMENT, actions: [],
      stages: [
        receive('text', 36544, '0a3d6c9f2e5b8a1d4c7f0e3b6a9d2c5f8e1b4a7d0c3f6e9b2a5d8c1f4e7b0a3d'),
        read(STATEMENT, 6, 3300),
        { key: 'verify', result: 'reject', ms: 2, summary: notInvoice.message, findings: [notInvoice],
          details: { checks: [{ name: 'It is an invoice', ok: false, detail: 'statement' }] } },
        skipped('vendor'), skipped('po'), skipped('duplicates'), skipped('amounts'),
        { key: 'decision', result: 'reject', ms: 12, summary: notInvoice.message, details: { ledger_id: null } },
      ],
      decision: {
        ...decisionBase(STATEMENT, 'V-1002', null), status: 'rejected', code: 'not_invoice', headline: notInvoice.message,
        reason: 'Only invoices are paid; statements, quotes, receipts and credit notes are filed.', owner: notInvoice.owner,
        next_step: notInvoice.next_step, amount: null,
      },
    };
  }

  // A run that crashed half-way, to check the error layout.
  function failure() {
    const sc = approved();
    sc.stages = [...sc.stages.slice(0, 4),
      { key: 'po', status: 'failed', ms: 3, summary: 'Unexpected error: database is locked' },
      ...['duplicates', 'amounts', 'decision'].map((key) => ({ key, result: 'skipped', summary: 'Not run: the run stopped with an error.' }))];
    sc.decision = null;
    sc.error = 'OperationalError: database is locked';
    return sc;
  }

  const SCENARIOS = { approved, dupExact, charge, duplicate, statement, failure };
  const TITLES = {
    receive: 'Receive file', read: AI ? 'Read invoice (AI)' : 'Read invoice (text parser)', verify: 'Check the reading', vendor: 'Match vendor',
    po: 'Find purchase order', duplicates: 'Duplicate check', amounts: 'Compare with PO', decision: 'Decide & record',
  };

  // ---------- runs ----------

  // `row` is what the dashboard lists for older runs, so the history looks like a real demo
  // (opening one shows the closest scenario: mock data is for checking layouts only).
  const HISTORY = [
    { id: 1, ago: 58, scenario: 'approved' },
    { id: 2, ago: 55, scenario: 'dupExact' },
    { id: 3, ago: 52, scenario: 'charge', review: { status: 'approved', reviewer: 'Dana Reyes', note: 'Buyer confirmed the rush fee by email; PO amended.', decided_at: iso(minutesAgo(41)), ledger_id: 7 } },
    { id: 4, ago: 49, scenario: 'approved', file_name: 'CS-7731.pdf', row: { vendor: 'Corwin Supply Co.', invoice_number: 'CS-7731', po_number: 'PO-5112', amount: '10240.00', headline: 'Matches PO-5112 line by line.' } },
    { id: 5, ago: 46, scenario: 'charge', file_name: 'TarnVale_Invoice_TV-2139.pdf',
      row: { vendor: 'Tarn & Vale Interiors LLC', invoice_number: 'TV-2139', po_number: 'PO-4418', amount: '24000.00', headline: 'Asks for $24,000.00, but only $16,800.00 is left on PO-4418 — deposit TV-2071 ($7,200.00) was already billed.' },
      review: { status: 'rejected', reviewer: 'Priya Nair', note: 'Asked Tarn & Vale for a final invoice net of the deposit.', decided_at: iso(minutesAgo(44)) } },
    { id: 6, ago: 43, scenario: 'approved', file_name: 'TarnVale_Invoice_TV-2144.pdf', row: { vendor: 'Tarn & Vale Interiors LLC', invoice_number: 'TV-2144', po_number: 'PO-4418', amount: '16800.00', headline: 'Matches PO-4418 line by line.' } },
    { id: 7, ago: 40, scenario: 'duplicate' },
    { id: 8, ago: 37, scenario: 'approved', file_name: 'Merrow_Invoice_MF-1187.pdf', row: { vendor: 'Merrow Facilities Services', invoice_number: 'MF-1187', po_number: 'PO-3301', amount: '4500.00', headline: 'Matches PO-3301 line by line.' } },
    { id: 9, ago: 34, scenario: 'statement' },
    { id: 10, ago: 31, scenario: 'charge', file_name: 'QC-905.pdf', row: { vendor: 'Quillon Components Inc.', invoice_number: 'QC-905', po_number: 'PO-2207', amount: '6495.00', headline: 'No PO number on the invoice. Likely PO-2207 — the only open PO for Quillon Components Inc., 400 left at $30.00.' } },
    { id: 11, ago: 28, scenario: 'charge', file_name: 'HOS-2210.pdf', row: { vendor: 'Halberd Office Supply', invoice_number: 'HOS-2210', po_number: 'PO-8812', amount: '4827.95', headline: "'Halberd Office Supply' isn't on the approved vendor list." } },
    { id: 12, ago: 25, scenario: 'charge', file_name: 'Tilworth_freight_Nov.pdf', row: { vendor: 'Tilworth Logistics LLC', invoice_number: null, po_number: 'PO-6035', amount: '2790.00', headline: "No invoice number, so we can't check whether it was paid before." } },
    { id: 13, ago: 12, scenario: 'failure', file_name: 'scan_20261127_101502.pdf' },
  ];
  const runs = params.get('empty') === '1' ? [] : HISTORY.map((r) => ({ ...r, created: minutesAgo(r.ago), source: 'sample', epoch: 1 }));

  // Build the run as GET /api/runs/{id} returns it, as far as it has got by now.
  function buildRun(r) {
    const sc = SCENARIOS[r.scenario]();
    const elapsed = Date.now() - r.created;
    let t = 0;
    let readEnd = Infinity;
    const stages = sc.stages.map((s) => {
      const start = t;
      const base = { key: s.key, title: TITLES[s.key], status: 'pending', result: null, summary: null, started_at: null,
        finished_at: null, duration_ms: null, details: {}, findings: [] };
      if (s.result === 'skipped') return elapsed >= start ? { ...base, status: 'skipped', result: 'skipped', summary: s.summary } : base;
      t += s.ms;
      if (s.key === 'read') readEnd = t;
      if (elapsed < start) return base;
      if (elapsed < t) return { ...base, status: 'running', started_at: iso(r.created + start) };
      return { ...base, status: s.status || 'done', result: s.status === 'failed' ? null : s.result, summary: s.summary,
        details: s.details || {}, findings: s.findings || [], started_at: iso(r.created + start), finished_at: iso(r.created + t), duration_ms: s.ms };
    });
    const done = elapsed >= t;
    const decision = done ? sc.decision : null;
    const review = r.review || (decision && decision.status === 'needs_review' ? { status: 'open', opened_at: iso(r.created + t) } : null);
    const open = review && review.status === 'open' && r.epoch === epoch;
    return {
      id: r.id, created_at: iso(r.created), finished_at: done ? iso(r.created + t + 40) : null,
      status: done ? (sc.error ? 'error' : 'done') : 'running', file_name: r.file_name || sc.file_name, source: r.source,
      sample_id: r.sample_id || null, reader: AI ? 'ai' : 'text', epoch: r.epoch, duration_ms: done ? t + 40 : null, stages,
      extracted: elapsed >= readEnd ? sc.extracted : null, decision, review: done ? review : null,
      review_actions: done && open ? sc.actions : [], error: done ? (sc.error || null) : null,
    };
  }

  function listItem(r) {
    const run = buildRun(r);
    const d = run.decision || {};
    const row = r.row || {};
    const field = (key) => (key in row ? row[key] : (d[key] === undefined ? null : d[key]));
    return {
      id: run.id, created_at: run.created_at, file_name: run.file_name, vendor: field('vendor'), invoice_number: field('invoice_number'),
      po_number: field('po_number'), amount: field('amount'), decision_status: run.status === 'done' ? d.status : null,
      headline: field('headline'), duration_ms: run.duration_ms, review_status: run.review ? run.review.status : null, status: run.status,
      epoch: r.epoch,
    };
  }

  function stats() {
    const all = runs.map(listItem);
    const done = all.filter((r) => r.status === 'done');
    const countOf = (s) => done.filter((r) => r.decision_status === s).length;
    // cleared for payment: approved by the rules, or approved on review (like /api/stats)
    const cleared = done.filter((r) => r.decision_status === 'approved' || r.review_status === 'approved');
    const approvedSum = cleared.reduce((s, r) => s + Number(r.amount || 0), 0);
    return {
      total: all.length, approved: countOf('approved'), needs_review: countOf('needs_review'), rejected: countOf('rejected'),
      errors: all.filter((r) => r.status === 'error').length, open_reviews: all.filter((r) => r.review_status === 'open').length,
      avg_duration_ms: done.length ? Math.round(done.reduce((s, r) => s + r.duration_ms, 0) / done.length) : null,
      approved_amount: approvedSum.toFixed(2),
    };
  }

  function create(scenario, source, fileName, sampleId) {
    const id = runs.reduce((max, r) => Math.max(max, r.id), 0) + 1;
    runs.unshift({ id, created: Date.now(), scenario, file_name: fileName, source, sample_id: sampleId, epoch });
    return { id };
  }

  const SAMPLES = [
    ['ashlow-30418', 'Ashlow_Print_Invoice_INV-30418.pdf', 'Ashlow Print Co. - INV-30418', 'Holiday print run: three lines plus sales tax', 'demo', 1, false, 'approved'],
    ['corwin-7702', 'CS-7702.pdf', 'Corwin Supply Co. - CS-7702', 'Shipping boxes for the Dallas DC', 'demo', 2, false, 'charge'],
    ['corwin-7731', 'CS-7731.pdf', 'Corwin Supply Co. - CS-7731', 'Shipping boxes for the San Antonio DC', 'demo', 3, false, 'approved'],
    ['tarnvale-2139', 'TarnVale_Invoice_TV-2139.pdf', 'Tarn & Vale Interiors - TV-2139', 'Office fit-out: final invoice', 'demo', 4, false, 'charge'],
    ['tarnvale-2144', 'TarnVale_Invoice_TV-2144.pdf', 'Tarn & Vale Interiors - TV-2144', 'Office fit-out: final invoice, reissued', 'demo', 5, false, 'approved'],
    ['merrow-1179', 'scan_20261126_093214.pdf', 'Merrow Facilities - scanned invoice', 'Monthly cleaning, paper invoice scanned in the mailroom', 'demo', 6, true, 'duplicate'],
    ['merrow-1187', 'Merrow_Invoice_MF-1187.pdf', 'Merrow Facilities - MF-1187', 'Monthly cleaning invoice', 'demo', 7, false, 'approved'],
    ['corwin-statement', 'Corwin_Statement_Nov2026.pdf', 'Corwin Supply Co. - November statement', 'Monthly account statement from a vendor', 'more', 8, false, 'statement'],
    ['quillon-905', 'QC-905.pdf', 'Quillon Components - QC-905', 'Steel shelf brackets, second delivery', 'more', 9, false, 'charge'],
    ['halberd-2210', 'HOS-2210.pdf', 'Halberd Office Supply - HOS-2210', "Print invoice from a supplier you haven't used", 'more', 10, false, 'charge'],
    ['tilworth-nov', 'Tilworth_freight_Nov.pdf', 'Tilworth Logistics - November freight', 'Freight bill for November store deliveries', 'more', 11, false, 'charge'],
  ].map(([id, file, label, hint, group, order, scan, scenario]) => ({ id, file, label, hint, group, order, scan, scenario }));

  function review(id, body) {
    const r = runs.find((x) => x.id === id);
    if (!r) throw new App.ApiError(404, 'Run not found');
    const action = body && body.action;
    if (action !== 'approve' && action !== 'reject') throw new App.ApiError(400, 'action must be approve or reject');
    if (!String(body.note || '').trim()) throw new App.ApiError(400, 'Add a note: every manual decision needs a reason on record.');
    if (!buildRun(r).review_actions.includes(action)) throw new App.ApiError(400, 'This run has no open review (already decided, or closed by a demo reset).');
    r.review = { status: action === 'approve' ? 'approved' : 'rejected', note: body.note.trim(), reviewer: body.reviewer || 'Reviewer', decided_at: iso(Date.now()) };
    if (action === 'approve') {
      const sc = SCENARIOS[r.scenario]();
      const amounts = sc.stages.find((s) => s.key === 'amounts');
      const id2 = ledger.reduce((max, e) => Math.max(max, e.id), 0) + 1;
      const d = sc.decision;
      ledger.push(posting(id2, d.vendor_id, d.invoice_number, d.po_number, d.invoice_date, d.service_month, 'invoice', d.amount,
        sc.extracted.tax_amount || '0.00', amounts.details.proposed_posting.price_drift, amounts.details.proposed_posting.allocations,
        'review', id, `Approved by ${r.review.reviewer}: ${r.review.note}`));
      r.review.ledger_id = id2;
    }
    return buildRun(r);
  }

  // ---------- the router ----------

  async function request(method, path, body) {
    await sleep(120); // feel like a network
    if (params.get('down') === '1') throw new App.ApiError(0, "Can't reach the server. Check that it's running, then try again.");
    const url = new URL(path, location.origin);
    const p = url.pathname;
    let m;
    if (p === '/api/config') {
      return { reader: AI ? { mode: 'ai', label: 'AI reader: Claude Opus 5.5' } : { mode: 'text', label: 'Text parser — no AI key' },
        tolerance: { pct: '3', cap: '250.00' }, currency: 'USD', buyer: { name: 'Pellwood Home Goods, Inc.' }, max_upload_mb: 10, max_pages: 10, epoch, last_reset_at: lastReset };
    }
    if (p === '/api/samples') return clone(SAMPLES.map(({ scenario, ...s }) => s));
    if (p === '/api/stats') return stats();
    if (p === '/api/runs' && method === 'GET') {
      const status = url.searchParams.get('status');
      return { epoch, runs: runs.map(listItem).filter((r) => !status || r.decision_status === status) };
    }
    if (p === '/api/runs' && method === 'POST') {
      const file = body && typeof body.get === 'function' ? body.get('file') : null;
      if (!file || !file.size) throw new App.ApiError(400, 'The file is empty.');
      if (/error/i.test(file.name)) throw new App.ApiError(500, 'The server hit an error. Try again in a moment.');
      if (!/\.pdf$/i.test(file.name)) throw new App.ApiError(400, 'Only PDF files are accepted.');
      return create('approved', 'upload', file.name);
    }
    if ((m = /^\/api\/runs\/sample\/([^/]+)$/.exec(p))) {
      const sample = SAMPLES.find((s) => s.id === decodeURIComponent(m[1]));
      if (!sample) throw new App.ApiError(404, 'Unknown sample');
      return create(sample.scenario, 'sample', sample.file, sample.id);
    }
    if ((m = /^\/api\/runs\/(\d+)\/review$/.exec(p))) return clone(review(Number(m[1]), body));
    if ((m = /^\/api\/runs\/(\d+)$/.exec(p))) {
      const r = runs.find((x) => x.id === Number(m[1]));
      if (!r) throw new App.ApiError(404, 'Run not found');
      return clone(buildRun(r));
    }
    if (p === '/api/data') {
      return clone({ vendors: VENDORS, purchase_orders: POS.map((order) => poView(order, ledger)), ledger, epoch, last_reset_at: lastReset });
    }
    if (p === '/api/reset' && method === 'POST') {
      ledger = clone(OPENING);
      epoch += 1;
      lastReset = iso(Date.now());
      runs.forEach((r) => {
        const run = buildRun(r);
        if (run.review && run.review.status === 'open') r.review = { ...run.review, status: 'closed_by_reset', closed_at: lastReset };
      });
      return { ok: true, epoch };
    }
    throw new App.ApiError(404, 'Not found.');
  }

  window.MockApi = { request };
})();
