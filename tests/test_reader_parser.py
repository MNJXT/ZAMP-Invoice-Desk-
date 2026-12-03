"""The text parser (the reader without an AI key): the vendor comes from the document's
header, exactly as printed; the document type from a title line; the currency from what
the document says. Every digital sample must read exactly as before."""
import io
import subprocess
import sys
from pathlib import Path

import pytest
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen.canvas import Canvas
from test_pipeline import client, wait_for  # noqa: F401  (client is a fixture)

from app import checks, pdfinfo, reader
from app.sample_data import SAMPLES

ROOT = Path(__file__).resolve().parent.parent
DIGITAL = [s for s in SAMPLES if not s["scan"]]
BILL_TO = "BILL TO\nPellwood Home Goods, Inc.\nAttn: Accounts Payable\n2200 Harbor Point Rd, Suite 400"
TABLE = "Description Qty Unit Price Amount\nBrochure 400 6.50 2,600.00\nSubtotal 2,600.00\nTotal 2,600.00"


def parse(text: str) -> dict:
    return reader.normalize_invoice(reader.parse_text(text))


@pytest.fixture(scope="module")
def readings():
    """What the text parser reads from every digital sample."""
    if not all((ROOT / "samples" / s["file"]).is_file() for s in SAMPLES):
        subprocess.run([sys.executable, "tools/make_samples.py"], cwd=ROOT, check=True)
    found = {}
    for sample in DIGITAL:
        content = (ROOT / "samples" / sample["file"]).read_bytes()
        found[sample["id"]], _ = reader.TextReader().read(content, pdfinfo.inspect(content))
    return found


# What the demo is recorded with: the vendor printed in each sample's header, its type and currency.
EXPECTED = {
    "ashlow-30418": ("Ashlow Print Co.", "invoice", "USD"),
    "corwin-7702": ("Corwin Supply Co.", "invoice", "USD"),
    "corwin-7731": ("Corwin Supply Co.", "invoice", "USD"),
    "tarnvale-2139": ("Tarn & Vale Interiors LLC", "invoice", "USD"),
    "tarnvale-2144": ("Tarn & Vale Interiors LLC", "invoice", "USD"),
    "merrow-1187": ("Merrow Facilities Services", "invoice", "USD"),
    "corwin-statement": ("Corwin Supply Co.", "statement", "USD"),
    "quillon-905": ("Quillon Components Inc.", "invoice", "USD"),
    "halberd-2210": ("Halberd Office Supply", "invoice", "USD"),
    "tilworth-nov": ("Tilworth Logistics LLC", "invoice", "USD"),
}


def test_every_digital_sample_is_listed():
    assert sorted(EXPECTED) == sorted(s["id"] for s in DIGITAL)


@pytest.mark.parametrize("sample_id", sorted(EXPECTED))
def test_samples_read_their_vendor_type_and_currency(sample_id, readings):
    inv = readings[sample_id]
    assert (inv["vendor_name"], inv["document_type"], inv["currency"]) == EXPECTED[sample_id]
    assert inv["unreadable_fields"] == [] and inv["reader_notes"] is None  # one currency, no note


# ---- vendor: the header only, exactly as printed ------------------------------------------

def test_a_vendor_named_in_the_body_is_not_the_issuer():
    text = f"Halberd Office Supply\nINVOICE\n9 Commerce St\n{BILL_TO}\n{TABLE}\nPlease remit to Ashlow Print Co."
    assert parse(text)["vendor_name"] == "Halberd Office Supply"


def test_a_look_alike_name_is_kept_as_printed_and_held():
    """'Ashlow Print Company' contains the alias 'Ashlow Print'; it must not become it."""
    for text in (f"Ashlow Print Company\nINVOICE\n418 Commerce Blvd\n{BILL_TO}\n{TABLE}",
                 f"Ashlow Print Company\nINVOICE\nAshlow Print\n418 Commerce Blvd\n{BILL_TO}\n{TABLE}"):
        inv = parse(text)
        assert inv["vendor_name"] == "Ashlow Print Company"
        result, vendor = checks.match_vendor(inv)
        assert vendor is None and [f["code"] for f in result["findings"]] == ["vendor_unknown"]
        assert result["details"]["suggestions"] == ["Ashlow Print Co."]


def test_a_title_printed_beside_the_name_is_dropped():
    assert parse(f"Corwin Supply Co. | INVOICE\n1450 Industrial Pkwy\n{BILL_TO}")["vendor_name"] == "Corwin Supply Co."
    assert parse(f"INVOICE\nCorwin Supply Co.\n{BILL_TO}")["vendor_name"] == "Corwin Supply Co."


@pytest.mark.parametrize("header, vendor", [
    ("INVOICE\nFrom: Tilworth Logistics LLC\n2300 Irving Blvd", "Tilworth Logistics LLC"),
    ("INVOICE\nFrom\nTilworth Logistics LLC\n2300 Irving Blvd", "Tilworth Logistics LLC"),
    ("INVOICE\nInvoice No. QC-1\nSupplier: Quillon Components Inc.", "Quillon Components Inc."),
    ("INVOICE\nIssued by Merrow Facilities Services", "Merrow Facilities Services"),
])
def test_a_labelled_issuer_is_the_vendor(header, vendor):
    assert parse(f"{header}\n{BILL_TO}\n{TABLE}")["vendor_name"] == vendor


@pytest.mark.parametrize("header, vendor", [
    ("From: billing@ashlowprint.example\nAshlow Print Co.\nINVOICE", "Ashlow Print Co."),
    ("Vendor: www.ashlowprint.example\nAshlow Print Co.\nINVOICE", "Ashlow Print Co."),
    ("From: https://ashlowprint.example\nAshlow Print Co.\nINVOICE", "Ashlow Print Co."),
    ("Page 1 of 2\nHalberd Office Supply\nINVOICE", "Halberd Office Supply"),
    ("COPY\nHalberd Office Supply\nINVOICE", "Halberd Office Supply"),
    ("DUPLICATE INVOICE\nHalberd Office Supply", "Halberd Office Supply"),
    ("billing@halberd-office.example\n(512) 555-0199\nHalberd Office Supply\nINVOICE", "Halberd Office Supply"),
])
def test_an_email_web_address_page_number_or_copy_mark_is_never_the_vendor(header, vendor):
    assert parse(f"{header}\n{BILL_TO}\n{TABLE}\nPlease remit to Ashlow Print Co.")["vendor_name"] == vendor


def test_an_approved_name_under_a_stray_first_line_is_found():
    text = f"ORIGINAL\nMerrow Facilities Services\nINVOICE\n310 Aquarena Springs Dr\n{BILL_TO}"
    assert parse(text)["vendor_name"] == "Merrow Facilities Services"


def test_no_name_in_the_header_reads_no_vendor():
    """The bill-to block first and the vendor only in the notes: nothing is guessed."""
    assert parse(f"INVOICE\n{BILL_TO}\n{TABLE}\nPlease remit to Ashlow Print Co.")["vendor_name"] is None
    assert parse(f"{BILL_TO}\nAshlow Print Co.\n{TABLE}")["vendor_name"] is None


def test_the_buyer_in_the_bill_to_block_is_never_the_vendor():
    text = f"Tilworth Logistics LLC\nINVOICE\nBILL TO\nCorwin Supply Co.\n{TABLE}"
    assert parse(text)["vendor_name"] == "Tilworth Logistics LLC"


# ---- document type: from a title line ----------------------------------------------------

@pytest.mark.parametrize("text, doc_type", [
    ("Acme Ltd\nINVOICE\nPLEASE QUOTE OUR INVOICE NUMBER WITH YOUR PAYMENT", "invoice"),
    ("Acme Ltd\nINVOICE\nNO RECEIPT WILL BE ISSUED FOR CARD PAYMENTS", "invoice"),
    ("Acme Ltd STATEMENT OF ACCOUNT\nStatement Date 11/30/2026", "statement"),
    ("Acme Ltd\nRECEIPT No. R-114", "receipt"),
    # A centred title merged with the text beside it still counts (not paying is the safe side).
    ("Corwin Supply Co.\nAccount PELL-0042 STATEMENT OF ACCOUNT Page 1 of 1\nInvoice No. CS-7731", "statement"),
    ("Corwin Supply Co. CREDIT NOTE No. CN-12\nInvoice ref CS-7702", "credit_note"),
    ("Corwin Supply Co.\nRef CN-12 CREDIT MEMO for invoice CS-7702", "credit_note"),
    # QUOTE is a title only on its own, before a number or date, or at the end of the line.
    ("Acme Ltd\nINVOICE\nQUOTE REF Q-1123", "invoice"),
    ("Acme Ltd\nINVOICE\nQuotation Q-1123 accepted on 10/02/2026", "invoice"),
    ("Acme Ltd\nQUOTE", "quote"),
    ("Acme Ltd\nQUOTATION No. Q-1123", "quote"),
    ("Acme Ltd\nQUOTE # 1123", "quote"),
    ("Acme Ltd\nQUOTE NUMBER Q-1123", "quote"),
    ("Acme Ltd\nQUOTATION Date 10/02/2026", "quote"),
    ("Acme Ltd QUOTE\nValid for 30 days", "quote"),
])
def test_the_document_type_comes_from_a_title_line(text, doc_type):
    assert reader.parse_text(text)["document_type"] == doc_type


# ---- currency: what the document says ------------------------------------------------------

@pytest.mark.parametrize("printed, currency", [
    ("Total $2,600.00", "USD"),
    ("Total 2,600.00\nAll amounts in USD", "USD"),
    ("Total 2,600.00\nAll amounts in US dollars", "USD"),
    ("Total €2,600.00", "EUR"),
    ("Total 2,600.00\nAmounts in EUR", "EUR"),
    ("Total $2,600.00\nAll amounts in CAD", "CAD"),
    ("Total £2,600.00", "GBP"),
    ("Total 2,600.00", None),                     # none printed: the rules take it as USD
    ("Total 2,600.00\nAll amounts in US$", "USD"),
    ("Total USD 2,600.00", "USD"),
    ("Amount (EUR)\nTotal 2,600.00", "EUR"),
    ("Total CAD $2,600.00", "CAD"),                # '$' beside CAD is the Canadian dollar
    ("Amounts in the table are net of discounts.\nCurrency: EUR\nTotal 2,600.00", "EUR"),
    ("Total 2,600.00\nAmounts in EUR\nUSD account details on file", "EUR"),
    # A code that is not beside an amount is not a currency.
    ("CAD artwork prep 1 2,600.00 2,600.00\nTotal $2,600.00", "USD"),
    ("A4 CAD proof 1 2,600.00 2,600.00\nTotal $2,600.00", "USD"),
    ("Ref CHF-22\nTotal $2,600.00", "USD"),
])
def test_the_currency_is_the_one_printed(printed, currency):
    inv = parse(f"Acme Ltd\nINVOICE\n{printed}")
    assert inv["currency"] == currency and inv["unreadable_fields"] == []


@pytest.mark.parametrize("printed", [
    "Total 2,600.00 USD (2,410.00 EUR)",           # two codes
    "Total € 2,600.00 (approx $2,800)",            # two signs
    "Billed in € - approx $5,210 at today's rate",
    "Total USD 2,600.00\nTotal €2,410.00",          # a code and a sign that disagree
    "Amounts in EUR\nCurrency: USD",                # two stated
])
def test_two_printed_currencies_make_the_currency_unreadable(printed):
    """Never None: the rules take None as USD and would book euro amounts as dollars."""
    inv = parse(f"Acme Ltd\nINVOICE\n{printed}")
    assert inv["currency"] is None and inv["unreadable_fields"] == ["currency"]
    assert inv["reader_notes"] == reader.AMBIGUOUS_NOTE
    findings, _ = checks._missing_fields(inv)
    assert "read_unreadable" in [f["code"] for f in findings]  # held for a person


def test_an_invoice_in_euros_is_held_as_another_currency():
    inv = parse(f"Ashlow Print Co.\nINVOICE\nInvoice No. INV-1\nPO Number PO-8812\n{BILL_TO}\n"
                f"{TABLE}\nAll amounts in EUR")
    assert inv["currency"] == "EUR"
    assert any(f["code"] == "currency_mismatch" for f in checks._currency(inv, {"number": "PO-8812"}))


# ---- end to end: a digital PDF someone drags in, read by the text parser ---------------------

ASHLOW_BODY = ["BILL TO", "Pellwood Home Goods, Inc.", "Invoice No. INV-30999", "Invoice Date Nov 12, 2026",
               "PO Number PO-8812", "Due Date Dec 12, 2026", "Description Qty Unit Price Amount",
               "{first} 400 6.50 2,600.00", "Poster, A2, 200gsm matte 120 14.00 1,680.00",
               "Delivery to Austin stores 1 180.00 180.00", "Subtotal 4,460.00", "Sales Tax (8.25%) 367.95",
               "Total 4,827.95", "Amount Due 4,827.95"]


def pdf(lines: list) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=letter)
    for n, line in enumerate(lines):
        canvas.drawString(40, 750 - 16 * n, line)
    canvas.save()
    return buffer.getvalue()


def ashlow(head: list, first="Tri-fold brochure, A4, 150gsm gloss", foot=()) -> list:
    return head + [line.format(first=first) for line in ASHLOW_BODY] + list(foot)


def upload(client, name: str, lines: list) -> dict:  # noqa: F811  (the fixture's client)
    response = client.post("/api/runs", files={"file": (f"{name}.pdf", pdf(lines), "application/pdf")})
    assert response.status_code == 202
    run = wait_for(client, response.json()["id"])
    return {"decision": (run["decision"]["status"], run["decision"]["code"]),
            "currency": run["extracted"]["currency"], "vendor": run["extracted"]["vendor_name"],
            "doc_type": run["extracted"]["document_type"]}


@pytest.mark.parametrize("name, lines, decision, doc_type, vendor, currency", [
    ("statement_mid_line", ["Corwin Supply Co.", "Account PELL-0042 STATEMENT OF ACCOUNT Page 1 of 1", "BILL TO",
                            "Pellwood Home Goods, Inc.", "Invoice No. CS-7731", "Customer PO PO-5112",
                            "Item / Description Qty Unit Price Line Total",
                            "Corrugated shipping box 18x18x16, double wall (bundle of 25) 100 102.40 10,240.00",
                            "Subtotal 10,240.00", "Total Due 10,240.00", "All amounts in USD"],
     ("rejected", "not_invoice"), "statement", "Corwin Supply Co.", "USD"),
    ("two_currencies", ashlow(["Ashlow Print Co.", "INVOICE"], foot=["Total 4,827.95 EUR (5,210.00 USD)"]),
     ("needs_review", "read_unreadable"), "invoice", "Ashlow Print Co.", None),
    ("euro_and_dollar", ashlow(["Ashlow Print Co.", "INVOICE"],
                               foot=["Billed in \u20ac - approx $5,210 at today's rate"]),
     ("needs_review", "read_unreadable"), "invoice", "Ashlow Print Co.", None),
    ("cad_in_description", ashlow(["Ashlow Print Co.", "INVOICE"], first="Tri-fold brochure, CAD artwork prep",
                                  foot=["All amounts in US$"]),
     ("approved", None), "invoice", "Ashlow Print Co.", "USD"),
    ("from_label_email", ashlow(["From: billing@ashlowprint.example", "Ashlow Print Co.", "INVOICE"],
                                foot=["All amounts in USD"]),
     ("approved", None), "invoice", "Ashlow Print Co.", "USD"),
])
def test_dragged_in_pdfs_read_by_the_text_parser(client, name, lines,  # noqa: F811
                                                  decision, doc_type, vendor, currency):
    assert upload(client, name, lines) == {"decision": decision, "doc_type": doc_type,
                                           "vendor": vendor, "currency": currency}
