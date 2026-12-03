"""What each demo invoice PDF says. tools/make_samples.py renders these into samples/.

The app uses `id`, `file`, `group`, `order`, `label` and `hint` to list samples.
`expected` is only for tests and the demo script: it is never sent to the reader
model and never shown before a run. File names are what a vendor or a scanner
would produce, so they do not give the answer away.
"""
from decimal import Decimal as D

BILL_TO = ["Pellwood Home Goods, Inc.", "Attn: Accounts Payable", "2200 Harbor Point Rd, Suite 400", "Austin, TX 78701"]

ASHLOW = {"name": "Ashlow Print Co.",
          "lines": ["418 Commerce Blvd", "Round Rock, TX 78664", "billing@ashlowprint.example", "(512) 555-0148"]}
CORWIN = {"name": "Corwin Supply Co.",
          "lines": ["1450 Industrial Pkwy", "Dallas, TX 75207", "ar@corwinsupply.example", "(214) 555-0193"]}
TARNVALE = {"name": "Tarn & Vale Interiors LLC",
            "lines": ["77 West Lynn St, Studio 3", "Austin, TX 78703", "accounts@tarnvale.example", "(512) 555-0172"]}
MERROW = {"name": "Merrow Facilities Services",
          "lines": ["310 Aquarena Springs Dr", "San Marcos, TX 78666", "billing@merrowfs.example", "(512) 555-0126"]}
QUILLON = {"name": "Quillon Components Inc.",
           "lines": ["5200 Westpark Dr", "Houston, TX 77057", "invoices@quillon.example", "(713) 555-0117"]}
HALBERD = {"name": "Halberd Office Supply",
           "lines": ["9 Commerce St, Unit 12", "Austin, TX 78701", "accounts@halberd-office.example", "(512) 555-0199"]}
TILWORTH = {"name": "Tilworth Logistics LLC",
            "lines": ["2300 Irving Blvd", "Dallas, TX 75207", "billing@tilworth.example", "(214) 555-0161"]}

BOX = "Corrugated shipping box 18x18x16, double wall (bundle of 25)"
FITOUT = "Office fit-out, 3rd floor, Austin HQ - final (quote TV-Q-0917)"

SAMPLES = [
    # ---- demo set: happy path + three look-alike pairs -------------------------
    {
        "id": "ashlow-30418", "file": "Ashlow_Print_Invoice_INV-30418.pdf", "group": "demo", "order": 1,
        "label": "Ashlow Print Co. - INV-30418", "hint": "Holiday print run: three lines plus sales tax",
        "template": "modern", "accent": "#1f4e79", "scan": False, "title": "INVOICE",
        "vendor": ASHLOW, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Invoice No.", "INV-30418"), ("Invoice Date", "Nov 12, 2026"), ("PO Number", "PO-8812"),
                 ("Terms", "Net 30"), ("Due Date", "Dec 12, 2026")],
        "columns": ("Description", "Qty", "Unit Price", "Amount"),
        "lines": [
            ("Tri-fold brochure, A4, 150gsm gloss", D("400"), D("6.50"), D("2600.00")),
            ("Poster, A2, 200gsm matte", D("120"), D("14.00"), D("1680.00")),
            ("Delivery to Austin stores", D("1"), D("180.00"), D("180.00")),
        ],
        "totals": [("Subtotal", D("4460.00")), ("Sales Tax (8.25%)", D("367.95")),
                   ("Total", D("4827.95")), ("Amount Due", D("4827.95"))],
        "notes": ["Thank you for your business.", "Please remit to Ashlow Print Co. using the account details on file."],
        "expected": {"decision": "approved", "code": None, "payable": D("4827.95")},
    },
    {
        "id": "corwin-7702", "file": "CS-7702.pdf", "group": "demo", "order": 2,
        "label": "Corwin Supply Co. - CS-7702", "hint": "Shipping boxes for the Dallas DC",
        "template": "classic", "accent": "#333333", "scan": False, "title": "INVOICE",
        "vendor": CORWIN, "bill_to": BILL_TO,
        "ship_to": ["Pellwood Dallas DC", "8800 Logistics Dr", "Dallas, TX 75241"],
        "meta": [("Invoice #", "CS-7702"), ("Date", "11/18/2026"), ("Customer PO", "PO-5107"), ("Terms", "Net 30")],
        "columns": ("Item / Description", "Qty", "Unit Price", "Line Total"),
        "lines": [
            (BOX, D("100"), D("100.00"), D("10000.00")),
            ("Expedite fee - rush production and dispatch", D("1"), D("240.00"), D("240.00")),
        ],
        "totals": [("Subtotal", D("10240.00")), ("Sales Tax", D("0.00")), ("Total Due", D("10240.00"))],
        "notes": ["Resale certificate on file - no sales tax charged.", "Shipped 11/17/2026 via Corwin fleet."],
        "expected": {"decision": "needs_review", "code": "charge_not_on_po", "payable": D("10240.00")},
    },
    {
        "id": "corwin-7731", "file": "CS-7731.pdf", "group": "demo", "order": 3,
        "label": "Corwin Supply Co. - CS-7731", "hint": "Shipping boxes for the San Antonio DC",
        "template": "classic", "accent": "#333333", "scan": False, "title": "INVOICE",
        "vendor": CORWIN, "bill_to": BILL_TO,
        "ship_to": ["Pellwood San Antonio DC", "4100 Rittiman Rd", "San Antonio, TX 78218"],
        "meta": [("Invoice #", "CS-7731"), ("Date", "11/20/2026"), ("Customer PO", "PO-5112"), ("Terms", "Net 30")],
        "columns": ("Item / Description", "Qty", "Unit Price", "Line Total"),
        "lines": [(BOX, D("100"), D("102.40"), D("10240.00"))],
        "totals": [("Subtotal", D("10240.00")), ("Sales Tax", D("0.00")), ("Total Due", D("10240.00"))],
        "notes": ["Board price adjustment effective 11/15/2026: +$2.40 per bundle.",
                  "Resale certificate on file - no sales tax charged."],
        "expected": {"decision": "approved", "code": None, "payable": D("10240.00")},
    },
    {
        "id": "tarnvale-2139", "file": "TarnVale_Invoice_TV-2139.pdf", "group": "demo", "order": 4,
        "label": "Tarn & Vale Interiors - TV-2139", "hint": "Office fit-out: final invoice",
        "template": "elegant", "accent": "#5d4037", "scan": False, "title": "INVOICE",
        "vendor": TARNVALE, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Invoice Number", "TV-2139"), ("Invoice Date", "24 November 2026"),
                 ("Purchase Order", "PO-4418"), ("Project", "3rd floor fit-out, Austin HQ")],
        "columns": ("Description", "Qty", "Rate", "Amount"),
        "lines": [(FITOUT, D("1"), D("24000.00"), D("24000.00"))],
        "totals": [("Subtotal", D("24000.00")), ("Tax", D("0.00")), ("Total", D("24000.00")),
                   ("Balance Due", D("24000.00"))],
        "notes": ["Final invoice on completion of works.", "Payment due within 15 days."],
        "expected": {"decision": "needs_review", "code": "over_balance", "payable": D("24000.00")},
    },
    {
        "id": "tarnvale-2144", "file": "TarnVale_Invoice_TV-2144.pdf", "group": "demo", "order": 5,
        "label": "Tarn & Vale Interiors - TV-2144", "hint": "Office fit-out: final invoice, reissued",
        "template": "elegant", "accent": "#5d4037", "scan": False, "title": "INVOICE",
        "vendor": TARNVALE, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Invoice Number", "TV-2144"), ("Invoice Date", "26 November 2026"),
                 ("Purchase Order", "PO-4418"), ("Project", "3rd floor fit-out, Austin HQ")],
        "columns": ("Description", "Qty", "Rate", "Amount"),
        "lines": [(FITOUT, D("1"), D("24000.00"), D("24000.00"))],
        "totals": [("Subtotal", D("24000.00")), ("Tax", D("0.00")), ("Total", D("24000.00")),
                   ("Less: deposit received (invoice TV-2071)", D("-7200.00")), ("Balance Due", D("16800.00"))],
        "notes": ["Final invoice on completion of works, net of the 30% deposit.", "Replaces TV-2139.",
                  "Payment due within 15 days."],
        "expected": {"decision": "approved", "code": None, "payable": D("16800.00")},
    },
    {
        "id": "merrow-1179", "file": "scan_20261126_093214.pdf", "group": "demo", "order": 6,
        "label": "Merrow Facilities - scanned invoice", "hint": "Monthly cleaning, paper invoice scanned in the mailroom",
        "template": "typed", "accent": "#000000", "scan": True, "title": "INVOICE",
        "stamp": "RECEIVED NOV 26 2026",
        "vendor": MERROW, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Invoice No", "MF-1179"), ("Invoice Date", "11/25/2026"), ("PO No", "PO-3301"),
                 ("Service Period", "October 2026")],
        "columns": ("Description", "Qty", "Rate", "Amount"),
        "lines": [("Facility cleaning, Austin HQ - October 2026", D("1"), D("4500.00"), D("4500.00"))],
        "totals": [("Subtotal", D("4500.00")), ("Tax", D("0.00")), ("Total Due", D("4500.00"))],
        "notes": ["Monthly service per agreement PO-3301.", "Questions? billing@merrowfs.example"],
        "expected": {"decision": "needs_review", "code": "duplicate_possible", "payable": D("4500.00")},
    },
    {
        "id": "merrow-1187", "file": "Merrow_Invoice_MF-1187.pdf", "group": "demo", "order": 7,
        "label": "Merrow Facilities - MF-1187", "hint": "Monthly cleaning invoice",
        "template": "typed", "accent": "#000000", "scan": False, "title": "INVOICE",
        "vendor": MERROW, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Invoice No", "MF-1187"), ("Invoice Date", "12/01/2026"), ("PO No", "PO-3301"),
                 ("Service Period", "November 2026")],
        "columns": ("Description", "Qty", "Rate", "Amount"),
        "lines": [("Facility cleaning, Austin HQ - November 2026", D("1"), D("4500.00"), D("4500.00"))],
        "totals": [("Subtotal", D("4500.00")), ("Tax", D("0.00")), ("Total Due", D("4500.00"))],
        "notes": ["Monthly service per agreement PO-3301.", "Questions? billing@merrowfs.example"],
        "expected": {"decision": "approved", "code": None, "payable": D("4500.00")},
    },
    # ---- more test files: things that arrive in a real AP inbox ----------------
    {
        "id": "corwin-statement", "file": "Corwin_Statement_Nov2026.pdf", "group": "more", "order": 8,
        "label": "Corwin Supply Co. - November statement", "hint": "Monthly account statement from a vendor",
        "template": "classic", "accent": "#333333", "scan": False, "title": "STATEMENT OF ACCOUNT",
        "vendor": CORWIN, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Statement Date", "11/30/2026"), ("Account", "PELL-0042")],
        "columns": ("Date", "Reference", "Description", "Amount", "Status"),
        "statement_rows": [
            ("08/20/2026", "CS-6610", "Invoice - packing tape (PO-1189)", D("1342.30"), "Paid 09/18/2026"),
            ("11/18/2026", "CS-7702", "Invoice - shipping boxes (PO-5107)", D("10240.00"), "Open"),
            ("11/20/2026", "CS-7731", "Invoice - shipping boxes (PO-5112)", D("10240.00"), "Open"),
        ],
        "lines": [],
        "totals": [("Balance Outstanding", D("20480.00"))],
        "notes": ["Please quote invoice numbers with your payment."],
        "expected": {"decision": "rejected", "code": "not_invoice", "payable": None},
    },
    {
        "id": "quillon-905", "file": "QC-905.pdf", "group": "more", "order": 9,
        "label": "Quillon Components - QC-905", "hint": "Steel shelf brackets, second delivery",
        "template": "modern", "accent": "#2e7d32", "scan": False, "title": "INVOICE",
        "vendor": QUILLON, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Invoice No.", "QC-905"), ("Invoice Date", "Nov 19, 2026"),
                 ("Your Reference", "Order of Oct 5, 2026 - S. Okafor"), ("Terms", "Net 45")],
        "columns": ("Description", "Qty", "Unit Price", "Amount"),
        "lines": [("Shelf bracket, steel, 12 in", D("200"), D("30.00"), D("6000.00"))],
        "totals": [("Subtotal", D("6000.00")), ("Sales Tax (8.25%)", D("495.00")),
                   ("Total", D("6495.00")), ("Amount Due", D("6495.00"))],
        "notes": ["Second delivery of three."],
        "expected": {"decision": "needs_review", "code": "po_missing", "payable": D("6495.00")},
    },
    {
        "id": "halberd-2210", "file": "HOS-2210.pdf", "group": "more", "order": 10,
        "label": "Halberd Office Supply - HOS-2210", "hint": "Print invoice from a supplier you haven't used",
        "template": "elegant", "accent": "#4a148c", "scan": False, "title": "INVOICE",
        "vendor": HALBERD, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Invoice Number", "HOS-2210"), ("Invoice Date", "21 November 2026"),
                 ("Purchase Order", "PO-8812"), ("Terms", "Due on receipt")],
        "columns": ("Description", "Qty", "Rate", "Amount"),
        "lines": [
            ("Brochure printing, tri-fold, A4", D("400"), D("6.50"), D("2600.00")),
            ("Poster printing, A2", D("120"), D("14.00"), D("1680.00")),
            ("Delivery", D("1"), D("180.00"), D("180.00")),
        ],
        "totals": [("Subtotal", D("4460.00")), ("Sales Tax (8.25%)", D("367.95")),
                   ("Total", D("4827.95")), ("Balance Due", D("4827.95"))],
        "notes": ["Please pay by bank transfer on receipt."],
        "expected": {"decision": "needs_review", "code": "vendor_unknown", "payable": D("4827.95")},
    },
    {
        "id": "tilworth-nov", "file": "Tilworth_freight_Nov.pdf", "group": "more", "order": 11,
        "label": "Tilworth Logistics - November freight", "hint": "Freight bill for November store deliveries",
        "template": "classic", "accent": "#37474f", "scan": False, "title": "INVOICE",
        "vendor": TILWORTH, "bill_to": BILL_TO, "ship_to": None,
        "meta": [("Date", "11/30/2026"), ("Customer PO", "PO-6035"), ("Terms", "Net 15")],
        "columns": ("Item / Description", "Qty", "Unit Price", "Line Total"),
        "lines": [("Freight, Dallas DC to Austin stores (November)", D("1"), D("2790.00"), D("2790.00"))],
        "totals": [("Subtotal", D("2790.00")), ("Sales Tax", D("0.00")), ("Total Due", D("2790.00"))],
        "notes": ["14 trailer loads, 11/02/2026 to 11/27/2026."],
        "expected": {"decision": "needs_review", "code": "missing_invoice_number", "payable": D("2790.00")},
    },
]

# The order to run the demo set in, and what each run should end in. The first
# file is run twice: the second run must be rejected as a duplicate.
DEMO_SEQUENCE = [
    ("ashlow-30418", "approved", None),
    ("ashlow-30418", "rejected", "duplicate_exact"),
    ("corwin-7702", "needs_review", "charge_not_on_po"),
    ("corwin-7731", "approved", None),
    ("tarnvale-2139", "needs_review", "over_balance"),
    ("tarnvale-2144", "approved", None),
    ("merrow-1179", "needs_review", "duplicate_possible"),
    ("merrow-1187", "approved", None),
    ("corwin-statement", "rejected", "not_invoice"),
    ("quillon-905", "needs_review", "po_missing"),
    ("halberd-2210", "needs_review", "vendor_unknown"),
    ("tilworth-nov", "needs_review", "missing_invoice_number"),
]


def sample_by_id(sample_id):
    return next((s for s in SAMPLES if s["id"] == sample_id), None)
