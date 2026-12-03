"""Demo master data: approved vendors, purchase orders and the opening ledger.

Everything here is invented for the case study. Amounts are USD.
PO amounts are net of sales tax: tax is billed on the invoice and is not matched
against the PO.

Vendors and POs are fixed reference data. The opening ledger is the state the
demo starts from; "Reset demo data" restores it (run history is kept).
"""
from decimal import Decimal as D

CURRENCY = "USD"

BUYER = {
    "name": "Pellwood Home Goods, Inc.",
    "address": ["2200 Harbor Point Rd, Suite 400", "Austin, TX 78701"],
}

# Tolerance for unit-price differences against the PO: the lower of 3% of the
# PO total and $250, applied once per PO (drift already accepted on earlier
# invoices for the same PO, and any charge a reviewer accepted on it, is
# subtracted). The rules never let it cover new charges.
TOLERANCE_PCT = D("3")
TOLERANCE_CAP = D("250.00")

VENDORS = [
    {"id": "V-1001", "name": "Ashlow Print Co.", "aliases": ["Ashlow Print", "Ashlow Printing"],
     "city": "Round Rock, TX", "terms": "Net 30", "category": "Printing"},
    {"id": "V-1002", "name": "Corwin Supply Co.", "aliases": ["Corwin Supply"],
     "city": "Dallas, TX", "terms": "Net 30", "category": "Packaging"},
    {"id": "V-1003", "name": "Tarn & Vale Interiors LLC",
     "aliases": ["Tarn & Vale Interiors", "Tarn and Vale Interiors", "Tarn & Vale"],
     "city": "Austin, TX", "terms": "Net 15", "category": "Office fit-out"},
    {"id": "V-1004", "name": "Merrow Facilities Services", "aliases": ["Merrow Facilities"],
     "city": "San Marcos, TX", "terms": "Net 30", "category": "Cleaning"},
    {"id": "V-1005", "name": "Quillon Components Inc.", "aliases": ["Quillon Components"],
     "city": "Houston, TX", "terms": "Net 45", "category": "Store fixtures"},
    {"id": "V-1006", "name": "Brannock Packaging Ltd", "aliases": ["Brannock Packaging"],
     "city": "Fort Worth, TX", "terms": "Net 30", "category": "Packaging"},
    {"id": "V-1007", "name": "Tilworth Logistics LLC", "aliases": ["Tilworth Logistics"],
     "city": "Dallas, TX", "terms": "Net 15", "category": "Freight"},
]


def _line(n, description, unit, qty, unit_price, lump_sum=False):
    return {"line": n, "description": description, "unit": unit, "qty": D(qty),
            "unit_price": D(unit_price), "lump_sum": lump_sum}


PURCHASE_ORDERS = [
    {"number": "PO-8812", "vendor_id": "V-1001", "date": "2026-10-20", "status": "open",
     "buyer": "Dana Reyes (Marketing)", "description": "Holiday in-store print run",
     "recurring": False,
     "lines": [
         _line(1, "Tri-fold brochure, A4, 150gsm gloss", "each", "400", "6.50"),
         _line(2, "Poster, A2, 200gsm matte", "each", "120", "14.00"),
         _line(3, "Delivery to Austin stores", "lot", "1", "180.00", lump_sum=True),
     ]},
    {"number": "PO-5107", "vendor_id": "V-1002", "date": "2026-10-28", "status": "open",
     "buyer": "Sam Okafor (Warehouse)", "description": "Shipping boxes, Dallas DC",
     "recurring": False,
     "lines": [_line(1, "Corrugated shipping box 18x18x16, double wall (bundle of 25)", "bundle", "100", "100.00")]},
    {"number": "PO-5112", "vendor_id": "V-1002", "date": "2026-10-30", "status": "open",
     "buyer": "Sam Okafor (Warehouse)", "description": "Shipping boxes, San Antonio DC",
     "recurring": False,
     "lines": [_line(1, "Corrugated shipping box 18x18x16, double wall (bundle of 25)", "bundle", "100", "100.00")]},
    {"number": "PO-4418", "vendor_id": "V-1003", "date": "2026-09-15", "status": "open",
     "buyer": "Priya Nair (Facilities)",
     "description": "3rd floor office fit-out, Austin HQ (quote TV-Q-0917). Terms: 30% deposit on signing, balance on completion.",
     "recurring": False,
     "lines": [_line(1, "Office fit-out, 3rd floor, Austin HQ (quote TV-Q-0917)", "lump sum", "1", "24000.00", lump_sum=True)]},
    {"number": "PO-3301", "vendor_id": "V-1004", "date": "2026-09-25", "status": "open",
     "buyer": "Priya Nair (Facilities)", "description": "Monthly facility cleaning, Austin HQ, Oct 2026 to Sep 2027",
     "recurring": True, "period_start": "2026-10", "period_end": "2027-09",
     "lines": [_line(1, "Monthly facility cleaning, Austin HQ", "month", "12", "4500.00")]},
    {"number": "PO-2207", "vendor_id": "V-1005", "date": "2026-10-05", "status": "open",
     "buyer": "Sam Okafor (Warehouse)", "description": "Steel shelf brackets for store refits",
     "recurring": False,
     "lines": [_line(1, "Shelf bracket, steel, 12 in", "each", "600", "30.00")]},
    {"number": "PO-7731", "vendor_id": "V-1006", "date": "2026-10-12", "status": "open",
     "buyer": "Dana Reyes (Marketing)", "description": "Holiday gift boxes",
     "recurring": False,
     "lines": [_line(1, "Retail gift box, kraft, medium", "each", "3000", "6.15")]},
    {"number": "PO-6035", "vendor_id": "V-1007", "date": "2026-10-30", "status": "open",
     "buyer": "Sam Okafor (Warehouse)", "description": "November store replenishment freight",
     "recurring": False,
     "lines": [_line(1, "Freight, Dallas DC to Austin stores (November)", "lot", "1", "2790.00", lump_sum=True)]},
    {"number": "PO-1189", "vendor_id": "V-1002", "date": "2026-08-04", "status": "closed",
     "buyer": "Sam Okafor (Warehouse)", "description": "Packing tape",
     "recurring": False,
     "lines": [_line(1, "Packing tape, 48mm x 100m (case of 36)", "case", "20", "62.00")]},
]

# Invoices already posted before the demo starts. `allocations` say how much of
# each PO line the invoice used, valued at PO prices (net of tax).
OPENING_LEDGER = [
    {"vendor_id": "V-1003", "invoice_number": "TV-2071", "po_number": "PO-4418",
     "invoice_date": "2026-09-18", "service_month": None, "kind": "deposit",
     "amount_payable": D("7200.00"), "tax_amount": D("0.00"), "price_drift": D("0.00"),
     "allocations": [{"line": 1, "qty": D("0.3"), "value": D("7200.00")}],
     "note": "30% deposit on signing"},
    {"vendor_id": "V-1004", "invoice_number": "MF-1160", "po_number": "PO-3301",
     "invoice_date": "2026-11-02", "service_month": "2026-10", "kind": "invoice",
     "amount_payable": D("4500.00"), "tax_amount": D("0.00"), "price_drift": D("0.00"),
     "allocations": [{"line": 1, "qty": D("1"), "value": D("4500.00")}],
     "note": "Cleaning, October 2026"},
    {"vendor_id": "V-1005", "invoice_number": "QC-881", "po_number": "PO-2207",
     "invoice_date": "2026-10-20", "service_month": None, "kind": "invoice",
     "amount_payable": D("6495.00"), "tax_amount": D("495.00"), "price_drift": D("0.00"),
     "allocations": [{"line": 1, "qty": D("200"), "value": D("6000.00")}],
     "note": "First 200 brackets"},
    {"vendor_id": "V-1006", "invoice_number": "BP-5502", "po_number": "PO-7731",
     "invoice_date": "2026-10-25", "service_month": None, "kind": "invoice",
     "amount_payable": D("6657.38"), "tax_amount": D("507.38"), "price_drift": D("0.00"),
     "allocations": [{"line": 1, "qty": D("1000"), "value": D("6150.00")}],
     "note": "First 1,000 gift boxes"},
    {"vendor_id": "V-1002", "invoice_number": "CS-6610", "po_number": "PO-1189",
     "invoice_date": "2026-08-20", "service_month": None, "kind": "invoice",
     "amount_payable": D("1342.30"), "tax_amount": D("102.30"), "price_drift": D("0.00"),
     "allocations": [{"line": 1, "qty": D("20"), "value": D("1240.00")}],
     "note": "Packing tape, PO closed"},
]


def vendor_by_id(vendor_id):
    return next((v for v in VENDORS if v["id"] == vendor_id), None)


def po_by_number(number):
    return next((p for p in PURCHASE_ORDERS if p["number"] == number), None)


def po_total(po):
    return sum((l["qty"] * l["unit_price"] for l in po["lines"]), D("0")).quantize(D("0.01"))
