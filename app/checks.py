"""All business rules. Plain functions on plain dicts: no database, no AI.

The pipeline calls one function per stage, in this order:

    check_reading(inv, pdf_info)                -> StageResult                 "verify"
    match_vendor(inv)                           -> (StageResult, vendor|None)  "vendor"
    find_po(inv, vendor, ledger_rows=None)      -> (StageResult, po|None)      "po"
    check_duplicates(inv, vendor, po, ledger_rows, open_reviews, epoch, seen_runs)
                                                -> StageResult                 "duplicates"
    check_amounts(inv, vendor, po, ledger_rows) -> StageResult                 "amounts"
    decide(results, inv, vendor, po)            -> decision dict               "decision"

StageResult = {"result": "ok"|"note"|"hold"|"reject"|"skipped", "summary": str,
               "details": dict, "findings": [Finding]}
Finding     = {"code", "severity": "reject"|"hold"|"note", "message", "owner", "next_step"}

`inv` is the invoice as the reader returned it (money as Decimal). Ledger rows look
like seed.OPENING_LEDGER (plus run_id/source). Two amounts count as equal when they
differ by at most one cent.
"""
from __future__ import annotations

import calendar
import datetime as dt
import difflib
import re
from decimal import Decimal, InvalidOperation

from app import seed

CENT = Decimal("0.01")
ZERO = Decimal("0")
AP_CLERK, BUYER, PROCUREMENT = "AP clerk", "Buyer", "Procurement"

# Which hold/reject becomes the headline when there are several (first wins).
PRIORITY = [
    "unreadable_file", "not_invoice", "read_failed", "read_incomplete", "read_unreadable",
    "arithmetic", "read_unverified", "missing_invoice_number", "vendor_unknown",
    "duplicate_exact", "duplicate_pending", "duplicate_possible", "rebill_other_po", "period_missing",
    "po_not_found", "po_vendor_mismatch", "po_closed", "po_missing", "invoice_before_po", "period_outside_po",
    "currency_mismatch", "deposit_mismatch",
    "charge_not_on_po", "over_balance", "over_quantity", "price_over_tolerance", "tax_over_rate",
]

NOT_CHECKED = ["Goods or services received (no delivery records in this demo)",
               "Bank details (payment runs in another system)"]


# ---- small helpers ---------------------------------------------------------------------

def dec(value) -> Decimal | None:
    """Decimal from a Decimal, number or text such as "4827.95"; None if missing or not a number."""
    if value is None or isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).replace(",", "").replace("$", "").strip())
    except InvalidOperation:
        return None


def money(value) -> str:
    """$4,827.95 (negative: -$7,200.00)."""
    value = dec(value)
    if value is None:
        return "no amount"
    return f"{'-' if value < 0 else ''}${abs(value):,.2f}"


def qty_text(value) -> str:
    """400, 0.3, 12.5: a quantity without trailing zeros."""
    return format(dec(value).normalize(), "f")


def same_money(a, b) -> bool:
    return abs(dec(a) - dec(b)) <= CENT


def payable(inv: dict) -> Decimal | None:
    """What the invoice asks us to pay: the amount due, or else the total."""
    due = dec(inv.get("amount_due"))
    return due if due is not None else dec(inv.get("total"))


def normalize_text(text) -> str:
    """Lowercase, no punctuation, single spaces: 'Tarn & Vale, LLC' -> 'tarn vale llc'."""
    return " ".join(re.sub(r"[^\w\s]", "", str(text or "").lower()).split())


def norm_po_number(text) -> str | None:
    """'PO 8812', 'P.O. #8812', 'po-8812' and '8812' all become 'PO-8812'."""
    if not text:
        return None
    compact = re.sub(r"[^A-Za-z0-9]", "", str(text)).upper()
    match = re.fullmatch(r"(?:PO|PURCHASEORDER)?(?:NO|NUMBER)?(\d+)", compact)
    return f"PO-{match.group(1)}" if match else compact


def norm_invoice_number(number) -> str | None:
    """Duplicate-check key: uppercase letters and digits only, minus a re-send suffix after
    the digits. 'INV-30418', 'inv 30418', 'INV-30418-R', 'INV-30418 REV2' and
    'INV-30418 COPY' all become 'INV30418'."""
    if not number:
        return None
    compact = re.sub(r"[^A-Za-z0-9]", "", str(number)).upper()
    return re.sub(r"(?<=\d)(?:REV\d*|COPY|R)$", "", compact)


def finding(code, severity, message, owner=None, next_step=None) -> dict:
    return {"code": code, "severity": severity, "message": message, "owner": owner, "next_step": next_step}


def _priority(item: dict) -> int:
    return PRIORITY.index(item["code"]) if item["code"] in PRIORITY else len(PRIORITY)


def stage_result(findings: list, summary: str, details: dict | None = None) -> dict:
    """A stage's result is its worst finding: reject > hold > note > ok."""
    rank = {"ok": 0, "note": 1, "hold": 2, "reject": 3}
    result = max((f["severity"] for f in findings), key=rank.get, default="ok")
    return {"result": result, "summary": summary, "details": details or {}, "findings": findings}


def skipped(summary: str) -> dict:
    return {"result": "skipped", "summary": summary, "details": {}, "findings": []}


def _summary(findings: list, ok_text: str) -> str:
    """One line for the timeline: the most important problem (and how many more), else ok_text."""
    problems = sorted((f for f in findings if f["severity"] != "note"), key=_priority)
    if not problems:
        return ok_text
    more = f" (+{len(problems) - 1} more)" if len(problems) > 1 else ""
    return problems[0]["message"] + more


def _join(words: list) -> str:
    """['a'] -> 'a'; ['a', 'b', 'c'] -> 'a, b and c'."""
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _month_name(month: str) -> str:
    """'2026-10' -> 'October 2026'."""
    year, number = month.split("-")
    return f"{calendar.month_name[int(number)]} {year}"


def _iso_day(text) -> str | None:
    """'2026-11-12' if the text is a real date in that form, else None: unparsed text, and a
    date that doesn't exist such as '2026-02-30' (the reader keeps it as text), is never compared."""
    if not (isinstance(text, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", text)):
        return None
    try:
        dt.date.fromisoformat(text)
    except ValueError:
        return None
    return text


def _iso_month(text) -> str | None:
    """'2026-10' if the text is a month in that form, else None."""
    return text if isinstance(text, str) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", text) else None


def _day_name(day: str) -> str:
    """'2026-09-15' -> 'September 15, 2026'."""
    year, month, number = day.split("-")
    return f"{calendar.month_name[int(month)]} {int(number)}, {year}"


def _item_lines(inv: dict) -> list:
    """Invoice lines that say something (a description or an amount)."""
    return [line for line in inv.get("lines") or []
            if line.get("description") or line.get("amount") is not None]


def _buyer_name(po: dict) -> str:
    """'Sam Okafor (Warehouse)' -> 'Sam Okafor'."""
    return po["buyer"].split(" (")[0]


def _short_name(vendor: dict | None) -> str:
    """The shortest name we know a vendor by: 'Tarn & Vale Interiors LLC' -> 'Tarn & Vale'."""
    if not vendor:
        return "the vendor"
    return min([vendor["name"], *vendor.get("aliases", [])], key=len)


def _check(name: str, ok: bool | None, detail: str = "") -> dict:
    """One row of the ✓/✗ list on the run page (ok=None: couldn't be checked)."""
    return {"name": name, "ok": ok, "detail": detail}


# ---- stage "verify": check the reading ----------------------------------------------------

NOT_INVOICE = {
    "statement": "This is a statement of account, not an invoice — there's nothing to pay from it.",
    "credit_note": "This is a credit note, not an invoice — it lowers what we owe "
                   "instead of asking for payment.",
    "quote": "This is a quote, not an invoice — nothing is owed until the work is ordered and billed.",
    "receipt": "This is a receipt, not an invoice — it confirms a payment that was already made.",
}
NOT_INVOICE_OTHER = "This doesn't look like an invoice, so there's nothing to pay from it."
FIELD_LABELS = {"vendor_name": "vendor name", "invoice_number": "invoice number",
                "invoice_date": "invoice date", "due_date": "due date", "po_number": "PO number",
                "tax_amount": "tax", "amount_due": "amount due", "deposit_applied": "deposit",
                "service_period_text": "service period", "service_month": "service month"}


def check_reading(inv: dict, pdf_info: dict | None) -> dict:
    """Is it an invoice, is anything critical missing, do the numbers add up, and (digital
    PDFs) are the invoice number and total really printed in the file?"""
    doc_type = inv.get("document_type")
    if doc_type not in (None, "invoice"):  # None: the reader couldn't tell; the field checks handle it
        message = NOT_INVOICE.get(doc_type, NOT_INVOICE_OTHER)
        found = finding("not_invoice", "reject", message, AP_CLERK,
                        "Don't pay. File it with the vendor's records.")
        checks = [_check("It is an invoice", False, str(doc_type).replace("_", " "))]
        return stage_result([found], message, {"checks": checks})

    due = payable(inv)
    if due is not None and due < 0:  # a negative "invoice" is a credit: nothing to pay from it
        message = f"It asks for {money(due)}. A negative amount is a credit, not an invoice, so there's nothing to pay."
        found = finding("not_invoice", "reject", message, AP_CLERK, "Don't pay. File it with the vendor's records.")
        checks = [_check("It is an invoice", False, f"negative amount due ({money(due)})")]
        return stage_result([found], message, {"checks": checks})

    findings, checks = [], [_check("It is an invoice", True if doc_type else None, doc_type or "type not read")]
    for rule in (_missing_fields, _arithmetic, _text_layer):  # each returns (findings, check-list rows)
        found, rows = rule(inv, pdf_info)
        findings += found
        checks += rows
    ok_text = "Fields complete and the numbers add up."
    if "text" in ((pdf_info or {}).get("page_kinds") or []):
        ok_text = "Fields complete, the numbers add up, and the values match the PDF text."
    lines_total, subtotal = _lines_total(inv), dec(inv.get("subtotal"))
    details = {"checks": checks, "lines_total": lines_total,
               "subtotal_used": subtotal if subtotal is not None else lines_total}
    return stage_result(findings, _summary(findings, ok_text), details)


def _line_amount(line: dict) -> Decimal | None:
    """A line's amount: as printed, else quantity × unit price; None when neither was read."""
    amount, qty, price = dec(line.get("amount")), dec(line.get("quantity")), dec(line.get("unit_price"))
    if amount is None and qty is not None and price is not None:
        amount = (qty * price).quantize(CENT)
    return amount


def _lines_total(inv: dict) -> Decimal | None:
    """Sum of the line amounts (quantity × unit price where no amount is printed); None when
    there are no lines or a line has no amount at all."""
    amounts = [_line_amount(line) for line in _item_lines(inv)]
    return sum(amounts, ZERO) if amounts and None not in amounts else None


def _lines_balance(inv: dict) -> bool:
    """True when the lines that have an amount (printed, or quantity × unit price) already add
    up to the subtotal, or, with no subtotal printed, to what is asked for minus tax plus any
    deposit (within a cent). Then a line without an amount adds nothing: a no-charge row."""
    amounts = [amount for amount in map(_line_amount, _item_lines(inv)) if amount is not None]
    target, due = dec(inv.get("subtotal")), payable(inv)
    if target is None and due is not None:
        target = due - (dec(inv.get("tax_amount")) or ZERO) + (dec(inv.get("deposit_applied")) or ZERO)
    return bool(amounts) and target is not None and same_money(sum(amounts, ZERO), target)


def _is_scan(pdf_info: dict | None) -> bool:
    """True when the file has pages but none of them has a text layer."""
    kinds = (pdf_info or {}).get("page_kinds") or []
    return bool(kinds) and "text" not in kinds


def _missing_fields(inv: dict, pdf_info=None):
    """Vendor, invoice number, total and lines must be read. A field the reader marked as
    unreadable is reported as unreadable (never guessed), not as missing. When a deposit
    is deducted, the amount due must be read too: the total alone isn't what we pay."""
    unreadable = list(inv.get("unreadable_fields") or [])

    def absent(field):
        return inv.get(field) in (None, "") and field not in unreadable

    deposit = dec(inv.get("deposit_applied")) or ZERO
    # A line with no amount, and no quantity and unit price to work it out from, would be
    # valued at $0 against the PO: the invoice could ask for anything and post nothing.
    # Unless the lines that do have amounts already make up the invoice: then it is a
    # no-charge row ("Delivery - included at no charge"), and nothing is missing.
    no_amount = [str(n) for n, line in enumerate(_item_lines(inv), 1) if _line_amount(line) is None]
    if no_amount and _lines_balance(inv):
        no_amount = []
    amounts_label = (f"amount on line {no_amount[0]}" if len(no_amount) == 1
                     else f"amounts on lines {_join(no_amount)}" if no_amount else "")
    missing = [label for label, gone in [
        ("vendor name", absent("vendor_name")),
        ("invoice number", absent("invoice_number")),
        ("total", absent("total") and absent("amount_due")),
        ("amount due after the deposit", deposit > 0 and absent("amount_due") and not absent("total")),
        ("line items", not _item_lines(inv) and "lines" not in unreadable),
        (amounts_label, bool(no_amount) and "lines" not in unreadable),
    ] if gone]
    findings = []
    if missing == ["invoice number"]:
        findings.append(finding("missing_invoice_number", "hold",
                                "No invoice number, so we can't check whether it was paid before.",
                                AP_CLERK, "Ask the vendor to reissue the invoice with an invoice number."))
    elif missing:  # more than the number: one finding that lists everything missing
        # Built from the file, never from the reader's own note (that is model-written text).
        scan = " The file is a scanned image with no text layer." if _is_scan(pdf_info) else ""
        findings.append(finding("read_incomplete", "hold", f"The reader couldn't find the {_join(missing)}.{scan}",
                                AP_CLERK, "Open the PDF. If it's a readable invoice, key it in by hand; "
                                          "if not, ask the vendor for a clean copy."))
    checks = [_check("Vendor, invoice number, total and line amounts found", not missing,
                     f"missing: {_join(missing)}" if missing else "")]
    if unreadable:
        labels = _join([FIELD_LABELS.get(field, field.replace("_", " ")) for field in unreadable])
        findings.append(finding("read_unreadable", "hold",
                                f"Printed but not readable: {labels}. Nothing was guessed.", AP_CLERK,
                                "Check those fields on the PDF; ask the vendor for a clearer copy if needed."))
        checks.append(_check("Every printed field readable", False, labels))
    return findings, checks


def _arithmetic(inv: dict, pdf_info=None):
    """qty × price = amount on each line, lines = subtotal, then the totals: subtotal + tax
    = total and total - deposit = amount due. Some invoices take the deposit off before
    the Total line, and some print no Total at all; then the amount due must still follow
    from subtotal + tax - deposit. Each check runs only when its numbers were read."""
    name = "Lines, subtotal, tax and total add up"
    lines = _item_lines(inv)
    if not lines and all(inv.get(field) is None for field in ("subtotal", "total", "amount_due")):
        return [], [_check(name, None, "no amounts were read")]  # nothing to add up: not a pass
    findings, problems = [], []
    for n, line in enumerate(lines, 1):
        qty, price, amount = dec(line.get("quantity")), dec(line.get("unit_price")), dec(line.get("amount"))
        if None not in (qty, price, amount) and not same_money(qty * price, amount):
            problems.append(f"line {n}: {qty_text(qty)} × {money(price)} = {money(qty * price)}, "
                            f"but the invoice says {money(amount)}")
    lines_total = _lines_total(inv)
    subtotal = dec(inv.get("subtotal"))
    if subtotal is None and lines_total is not None:
        subtotal = lines_total
        findings.append(finding("subtotal_from_lines", "note",
                                f"No subtotal printed; using the sum of the lines ({money(lines_total)})."))
    elif subtotal is not None and lines_total is not None and not same_money(lines_total, subtotal):
        problems.append(f"the lines add up to {money(lines_total)}, but the subtotal says {money(subtotal)}")
    problems += _totals_problems(inv, subtotal)
    if not problems:
        problems += _payable_problem(inv, lines_total)
    if problems:
        findings.append(finding("arithmetic", "hold", "The numbers don't add up: " + "; ".join(problems) + ".",
                                AP_CLERK, "Ask the vendor for a corrected invoice."))
    return findings, [_check(name, not problems, "; ".join(problems))]


def _totals_problems(inv: dict, subtotal: Decimal | None) -> list:
    """The totals area: subtotal + tax, the Total line, the deposit and the amount due."""
    tax = dec(inv.get("tax_amount")) or ZERO
    deposit = dec(inv.get("deposit_applied")) or ZERO
    total, due = dec(inv.get("total")), dec(inv.get("amount_due"))
    gross = subtotal + tax if subtotal is not None else None
    problems = []
    if total is not None:
        # Usually Total = subtotal + tax and the deposit comes off after it. Some invoices
        # take the deposit off first, so their Total is already net of it.
        net_total = deposit > 0 and gross is not None and same_money(gross - deposit, total)
        if gross is not None and not net_total and not same_money(gross, total):
            problems.append(f"subtotal {money(subtotal)} + tax {money(tax)} = {money(gross)}, "
                            f"but the total says {money(total)}")
        if due is not None and net_total and not same_money(total, due):
            problems.append(f"the total {money(total)} already has the deposit taken off, "
                            f"but the amount due says {money(due)}")
        elif due is not None and not net_total and not same_money(total - deposit, due):
            problems.append(f"total {money(total)} - deposit {money(deposit)} = {money(total - deposit)}, "
                            f"but the amount due says {money(due)}")
    elif due is not None and gross is not None and not same_money(gross - deposit, due):
        # No Total line: the amount due is what we would pay, so it must still add up.
        problems.append(f"subtotal {money(subtotal)} + tax {money(tax)} - deposit {money(deposit)} = "
                        f"{money(gross - deposit)}, but the amount due says {money(due)}")
    return problems


def _payable_problem(inv: dict, lines_total: Decimal | None) -> list:
    """The last word on what we pay: the amount asked for must equal the lines + tax - the
    deposit (within a cent), whatever layout the totals area used. Runs only when the other
    arithmetic checks passed, so one mistake isn't reported twice."""
    due, deposit = payable(inv), dec(inv.get("deposit_applied")) or ZERO
    if due is None or lines_total is None or (deposit > 0 and dec(inv.get("amount_due")) is None):
        return []  # nothing to compare, or a deposit with no amount due (read_incomplete holds that)
    tax = dec(inv.get("tax_amount")) or ZERO
    expected = lines_total + tax - deposit
    if same_money(expected, due):
        return []
    return [f"lines {money(lines_total)} + tax {money(tax)} - deposit {money(deposit)} = {money(expected)}, "
            f"but the invoice asks for {money(due)}"]


def _amount_in_text(value: Decimal, compact_text: str) -> bool:
    """Is the amount printed in the text, as 10,240.00 or 10240.00?"""
    for printed in (f"{abs(value):,.2f}", f"{abs(value):.2f}"):
        # No digit just before or after: 240.00 must not match inside 10,240.00.
        if re.search(rf"(?<![\d,.]){re.escape(printed)}(?!\d)", compact_text):
            return True
    return False


def _text_layer(inv: dict, pdf_info: dict | None):
    """Digital PDF: the invoice number and total must appear in the file's own text layer
    (compared with all whitespace removed). A scan has no text layer, so only a note."""
    name = "Invoice number and total found in the PDF text"
    page_kinds = (pdf_info or {}).get("page_kinds") or []
    if not page_kinds:  # no file information: nothing to compare with
        return [], []
    if "text" not in page_kinds:
        if inv.get("total") is None and not inv.get("lines"):  # nothing was read: no arithmetic ran either
            message = "Scanned image: no text layer to cross-check the reading against."
        else:
            message = ("Scanned image: values could not be cross-checked against a text layer; "
                       "arithmetic checks still applied.")
        note = finding("not_cross_checked", "note", message)
        return [note], [_check(name, None, "scanned image: no text layer")]
    compact = "".join((pdf_info.get("text") or "").split()).lower()
    not_found = []
    number = inv.get("invoice_number")
    if number and "".join(str(number).split()).lower() not in compact:
        not_found.append(f"invoice number {number}")
    for field, label in (("total", "total"), ("amount_due", "amount due")):
        value = dec(inv.get(field))
        if value is not None and not _amount_in_text(value, compact):
            not_found.append(f"{label} {money(value)}")
    if not not_found:
        return [], [_check(name, True)]
    found = finding("read_unverified", "hold",
                    f"Not found in the PDF's own text: {_join(not_found)}. The reading may be wrong.",
                    AP_CLERK, "Compare the extracted values with the PDF before approving.")
    return [found], [_check(name, False, _join(not_found))]


# ---- stage "vendor": approved vendor list -----------------------------------------------------

def match_vendor(inv: dict):
    """Exact match (after normalising) against vendor names and aliases. Look-alike names
    are only listed as suggestions: they never count as a match."""
    printed = inv.get("vendor_name")
    if not printed:
        return skipped("No vendor name was read, so there is nothing to match."), None
    key = normalize_text(printed)
    for vendor in seed.VENDORS:
        for name in [vendor["name"], *vendor.get("aliases", [])]:
            if normalize_text(name) == key:
                summary = (f"{vendor['name']} ({vendor['id']}) is an approved vendor · "
                           f"{vendor['category']} · {vendor['terms']}.")
                details = {"vendor": dict(vendor), "printed_name": printed, "matched_on": name}
                return stage_result([], summary, details), vendor
    names = {normalize_text(v["name"]): v["name"] for v in seed.VENDORS}
    suggestions = [names[n] for n in difflib.get_close_matches(key, list(names), n=3, cutoff=0.75)]
    found = finding("vendor_unknown", "hold", f"'{printed}' isn't on the approved vendor list.", PROCUREMENT,
                    "Don't pay. Ask procurement whether this supplier should be onboarded.")
    return stage_result([found], found["message"], {"printed_name": printed, "suggestions": suggestions}), None


# ---- stage "po": find the purchase order ------------------------------------------------------

def po_balance(po: dict, ledger_rows) -> dict:
    """How much of each PO line is already billed (posted allocations) and what is left."""
    posted = [a for row in ledger_rows or [] if row.get("po_number") == po["number"]
              for a in row.get("allocations") or []]
    lines = []
    for line in po["lines"]:
        mine = [a for a in posted if int(a["line"]) == line["line"]]
        billed_qty = sum((dec(a["qty"]) for a in mine), ZERO)
        billed_value = sum((dec(a["value"]) for a in mine), Decimal("0.00"))  # money: "0.00", not "0"
        value = (line["qty"] * line["unit_price"]).quantize(CENT)
        lines.append({**line, "value": value, "billed_qty": billed_qty, "billed_value": billed_value,
                      "remaining_qty": line["qty"] - billed_qty, "remaining_value": value - billed_value})
    total = seed.po_total(po)
    billed = sum((line["billed_value"] for line in lines), ZERO)
    return {"number": po["number"], "total": total, "billed_value": billed,
            "remaining_value": total - billed, "lines": lines}


def posting_problem(po: dict, allocations: list, ledger_rows) -> str | None:
    """Why posting these allocations would take the PO past what was ordered (in total or
    on one line), or None if they fit. Checked again when a person approves a held
    invoice: a review can accept a price or a charge, but not bill more than the PO."""
    balance = po_balance(po, ledger_rows)
    left = balance["remaining_value"]
    value = sum((dec(a["value"]) for a in allocations), ZERO)
    if value > left + CENT:
        room = f"only {money(left)} is left" if left > 0 else "nothing is left"
        return f"it would bill {money(value)} against {po['number']}, but {room}"
    lines = {line["line"]: line for line in balance["lines"]}
    for a in allocations:
        line = lines[int(a["line"])]
        if line["lump_sum"] and dec(a["value"]) > line["remaining_value"] + CENT:
            return (f"it would bill {money(a['value'])} of {line['description']}, but only "
                    f"{money(line['remaining_value'])} of that line is left on {po['number']}")
        if not line["lump_sum"] and dec(a["qty"]) > line["remaining_qty"]:
            return (f"it would bill {qty_text(a['qty'])} × {line['description']}, but only "
                    f"{qty_text(line['remaining_qty'])} are left on {po['number']}")
    return None


def _po_view(po: dict, ledger_rows) -> dict:
    """The PO for display; given the ledger, it also shows billed and remaining amounts.
    (Without the ledger there is no total either, so the page can't draw a 0%-billed bar.)"""
    view = {key: value for key, value in po.items() if key != "lines"}
    if ledger_rows is None:
        return {**view, "lines": [dict(line) for line in po["lines"]]}
    balance = po_balance(po, ledger_rows)
    return {**view, "total": balance["total"], "billed_value": balance["billed_value"],
            "remaining_value": balance["remaining_value"], "lines": balance["lines"]}


def _what_is_left(po: dict, ledger_rows) -> str:
    """'400 left at $30.00' for a one-line priced PO, else '$16,800.00 left'.
    Without the ledger it describes the PO as ordered."""
    line = po["lines"][0]
    priced = len(po["lines"]) == 1 and not line["lump_sum"]
    if ledger_rows is None:
        return f"{qty_text(line['qty'])} ordered at {money(line['unit_price'])}" if priced \
            else f"{money(seed.po_total(po))} in total"
    balance = po_balance(po, ledger_rows)
    return f"{qty_text(balance['lines'][0]['remaining_qty'])} left at {money(line['unit_price'])}" if priced \
        else f"{money(balance['remaining_value'])} left"


def find_po(inv: dict, vendor: dict | None, ledger_rows=None):
    """Look up the printed PO, or suggest one when the vendor has exactly one open PO.

    Returns (StageResult, po). po is None when there is no usable PO; a suggested PO is
    a copy marked inferred=True. With ledger_rows the details show billed/remaining.
    """
    printed = inv.get("po_number")
    if printed:
        number = norm_po_number(printed)
        po = seed.po_by_number(number)
        if po is None:
            found = finding("po_not_found", "hold", f"{number} isn't one of our purchase orders.", AP_CLERK,
                            "Ask the vendor which PO this invoice is for.")
            return stage_result([found], found["message"], {"printed": printed, "po_number": number}), None
        details = {"printed": printed, "po_number": number, "inferred": False, "po": _po_view(po, ledger_rows)}
        # Checked even when the vendor is unknown: it shows whose PO the invoice is quoting.
        if vendor is None or po["vendor_id"] != vendor["id"]:
            owner = seed.vendor_by_id(po["vendor_id"])["name"]
            invoice_vendor = vendor["name"] if vendor else inv.get("vendor_name")
            message = (f"{number} belongs to {owner}, not {invoice_vendor.rstrip('.')}." if invoice_vendor
                       else f"{number} belongs to {owner}, but the vendor on the invoice couldn't be read.")
            found = finding("po_vendor_mismatch", "hold", message, AP_CLERK,
                            f"Don't pay against {number}. Ask the vendor for the right PO number.")
            return stage_result([found], message, details), None
        if po["status"] != "open":
            found = finding("po_closed", "hold",
                            f"{number} is closed, so nothing more should be billed against it.", BUYER,
                            f"Ask the buyer ({_buyer_name(po)}) whether this should be paid; "
                            "the PO would have to be reopened first.")
            return stage_result([found], found["message"], details), po  # amounts still runs, to show why
        summary = f"{number}: {po['description'].rstrip('.')}. Open, buyer {po['buyer']}."
        found = _dates(inv, po)
        return stage_result(found, _summary(found, summary), details), po

    # No PO printed: at most we can suggest one, and a person has to confirm it.
    if vendor is None:
        if not inv.get("vendor_name"):  # nothing useful was read (e.g. a scan through the text parser)
            return skipped("No vendor or PO number was read, so there is no PO to look up."), None
        found = finding("po_missing", "hold", "No PO number on the invoice.", AP_CLERK,
                        "Ask the vendor for the PO number.")
        return stage_result([found], found["message"], {"candidates": []}), None
    open_pos = [p for p in seed.PURCHASE_ORDERS if p["vendor_id"] == vendor["id"] and p["status"] == "open"]
    candidates = [p["number"] for p in open_pos]
    if len(open_pos) == 1:
        po = open_pos[0]
        found = finding("po_missing", "hold",
                        f"No PO number on the invoice. Likely {po['number']} — the only open PO for "
                        f"{vendor['name']}, {_what_is_left(po, ledger_rows)}.",
                        BUYER, f"Ask the buyer to confirm {po['number']}, then approve.")
        details = {"printed": None, "po_number": po["number"], "inferred": True,
                   "candidates": candidates, "po": _po_view(po, ledger_rows)}
        return stage_result([found], found["message"], details), {**po, "inferred": True}
    if open_pos:
        message = (f"No PO number on the invoice. {vendor['name']} has {len(open_pos)} open POs: "
                   f"{_join(candidates)}.")
        next_step = "Ask the buyer which PO this invoice belongs to."
    else:
        message = f"No PO number on the invoice, and {vendor['name']} has no open PO."
        next_step = "Ask procurement whether this was ordered; there is no PO to pay it against."
    found = finding("po_missing", "hold", message, BUYER, next_step)
    return stage_result([found], message, {"candidates": candidates}), None


def _dates(inv: dict, po: dict) -> list:
    """Dates against the printed PO. Only dates read in full (YYYY-MM-DD, YYYY-MM) are compared:
    1. An invoice can't be dated before its PO was raised (a typo, or work ordered without a PO).
    2. A monthly PO pays only for the months of its service period."""
    findings = []
    day, raised = _iso_day(inv.get("invoice_date")), _iso_day(po.get("date"))
    if day and raised and day < raised:
        findings.append(finding("invoice_before_po", "hold",
                                f"Dated {_day_name(day)}, before {po['number']} was raised on {_day_name(raised)}.",
                                BUYER, f"Ask the buyer ({_buyer_name(po)}) whether this was ordered before "
                                       f"{po['number']} existed. If the date is wrong, ask the vendor for a "
                                       "corrected invoice."))
    month = _iso_month(inv.get("service_month"))
    start, end = _iso_month(po.get("period_start")), _iso_month(po.get("period_end"))
    if po.get("recurring") and month and start and end and not start <= month <= end:
        findings.append(finding("period_outside_po", "hold",
                                f"Bills for {_month_name(month)}, but {po['number']} covers {_month_name(start)} "
                                f"to {_month_name(end)}.",
                                BUYER, f"Ask the buyer ({_buyer_name(po)}) whether the service was extended "
                                       f"beyond {po['number']}. If not, ask the vendor which month this covers."))
    return findings


# ---- stage "duplicates": paid before, or already waiting? -------------------------------------

SIDE_BY_SIDE = "Compare the two side by side. If it's a re-send, reject it and tell the vendor."


def check_duplicates(inv: dict, vendor: dict | None, po: dict | None, ledger_rows, open_reviews,
                     epoch, seen_runs) -> dict:
    """Same vendor only. Rejects the same invoice number already posted or already waiting
    for review; holds when the PO was already billed, or is waiting to be billed, for the
    same month (monthly PO) or the same amount (one-off PO) under another number; holds when
    an invoice on another PO of the vendor, posted or waiting for review, billed the same
    items for the same amount (a possible re-bill). The holds are only notes when the PO was
    inferred.

    open_reviews: runs waiting for a person ({"id", "invoice_number", "epoch", "decision",
    "review"}: the review keeps the ledger entry an approval would post);
    seen_runs: earlier runs of exactly the same file ({"id"}).
    """
    if vendor is None:
        why = "The vendor isn't on the approved list" if inv.get("vendor_name") else "No vendor name was read"
        return skipped(f"{why}, so there is no history to compare with.")
    findings, match = [], None
    key = norm_invoice_number(inv.get("invoice_number"))
    posted = [r for r in ledger_rows or [] if r.get("vendor_id") == vendor["id"]]
    waiting = [r for r in open_reviews or []
               if (r.get("decision") or {}).get("vendor_id") == vendor["id"] and r.get("epoch", epoch) == epoch]

    same_number = [r for r in posted if key and norm_invoice_number(r.get("invoice_number")) == key]
    same_waiting = [r for r in waiting if key and norm_invoice_number(r.get("invoice_number")) == key]
    if same_number:
        match = same_number[0]
        findings.append(finding("duplicate_exact", "reject",
                                f"Already processed: {match['invoice_number']} was {_status_phrase(match)}.", AP_CLERK,
                                "Don't pay it again. Tell the vendor it was already processed."))
    elif same_waiting:
        match = same_waiting[0]
        findings.append(finding("duplicate_pending", "reject",
                                f"The same invoice is already waiting for review (run #{match['id']}).",
                                AP_CLERK, f"Decide run #{match['id']}; this copy needs no action."))

    # Another invoice number can still bill the same thing twice.
    ok_text = (f"No duplicate: checked {_plural(len(posted), 'posted invoice')} and "
               f"{_plural(len(waiting), 'open review')} from {vendor['name'].rstrip('.')}.")  # no "Co.."
    if po is not None:
        earlier, found = _same_po_bill(inv, po, posted, waiting, key)
        if earlier is None:  # nothing on this PO: was the same bill paid on another one?
            earlier, rebill = _rebill(inv, po, posted, waiting, key)
            found += rebill
        if po.get("inferred") and found:
            # An inferred PO is only a guess, too weak to hold an invoice as a duplicate,
            # but the buyer confirming the PO should still see what it was billed for.
            found = [{**f, "severity": "note",
                      "message": f"{f['message']} (A note only: {po['number']} is a guess until the buyer "
                                 "confirms it.)"} for f in found]
            ok_text = found[0]["message"]
        findings += found
        match = match or earlier

    if seen_runs:
        ids = [f"#{r.get('id')}" for r in seen_runs]
        listed = ", ".join(ids[-3:]) + (f" and {len(ids) - 3} earlier" if len(ids) > 3 else "")  # latest three
        findings.append(finding("same_file", "note", f"This exact file was run before (run {listed})."))

    details = {"posted_checked": len(posted), "reviews_checked": len(waiting),
               "same_file_runs": [r.get("id") for r in seen_runs or []]}
    if match:
        details["matched"] = {k: match.get(k) for k in ("id", "run_id", "source", "invoice_number", "invoice_date",
                                                        "po_number", "service_month", "amount_payable", "amount")
                              if match.get(k) is not None}
        details["compare"] = _compare(inv, po, match)
    return stage_result(findings, _summary(findings, ok_text), details)


def _waiting_field(record: dict, field: str):
    """A field of an earlier invoice: a ledger row has it, a run waiting for review keeps
    most of it in its decision."""
    if field in record and record[field] is not None:
        return record[field]
    return (record.get("decision") or {}).get(field)


def _earlier_amount(record: dict):
    """What an earlier invoice asked for: a ledger row's amount payable, a waiting run's amount."""
    if "amount_payable" in record:
        return record["amount_payable"]
    return dec(_waiting_field(record, "amount"))


def _same_po_bill(inv: dict, po: dict, posted: list, waiting: list, key):
    """(earlier invoice, findings): a monthly PO billed twice for the same month, or a
    one-off PO billed twice for the same amount, under different invoice numbers. Posted
    invoices are compared first, then runs waiting for review on the same printed PO.
    (The same number is the exact-duplicate rule's job. Without a number, every earlier
    invoice on the PO is compared, including ones that had no number either.)"""
    waiting_on_po = [r for r in waiting if not (r.get("decision") or {}).get("po_inferred")]  # a guess isn't a PO
    on_po = [r for r in posted + waiting_on_po if _waiting_field(r, "po_number") == po["number"]
             and (key is None or norm_invoice_number(r.get("invoice_number")) != key)]
    if po.get("recurring"):
        month = inv.get("service_month")
        if not month:
            return None, [finding("period_missing", "hold",
                                  f"{po['number']} is billed monthly, but the invoice doesn't say which month "
                                  "it covers.", AP_CLERK,
                                  "Ask the vendor which month this covers, then check that month isn't "
                                  "already billed.")]
        earlier = next((r for r in on_po if _waiting_field(r, "service_month") == month), None)
        message = (f"Second bill for {_month_name(month)}: {_number(earlier)} "
                   f"({money(_earlier_amount(earlier))}, {_status_phrase(earlier)}) covers the same month "
                   f"on {po['number']}.") if earlier else None
    else:
        amount = payable(inv)
        earlier = next((r for r in on_po if amount is not None and _earlier_amount(r) is not None
                        and same_money(_earlier_amount(r), amount)), None)
        verb = "already waiting for review" if earlier is not None and _is_waiting(earlier) else "already billed"
        message = (f"Same amount {verb} on {po['number']}: {_number(earlier)} "
                   f"({money(_earlier_amount(earlier))}, {_status_phrase(earlier)}) asked for exactly this much."
                   ) if earlier else None
    if earlier is None:
        return None, []
    return earlier, [finding("duplicate_possible", "hold", message, AP_CLERK, SIDE_BY_SIDE)]


def _rebill(inv: dict, po: dict, posted: list, waiting: list, key):
    """(earlier invoice, findings): the same items for the same amount on ANOTHER PO of the
    vendor under another number, posted or waiting for review: the same delivery billed
    twice. "The same items" means the same PO items in the same quantities, the same price
    difference over the PO and the same charges that aren't on a PO, each worked out the
    same way on both sides. Two real deliveries on two POs look like this too, so it is a
    hold for a person, never a reject. A waiting run counts (a vendor re-sends exactly when
    the first copy is stuck in review, and the copy could be approved by the rules); it is
    compared through the ledger entry its approval would post. A run whose PO was only a
    guess isn't compared (a guess isn't a PO); approving it re-checks against the ledger."""
    amount, lines = payable(inv), _item_lines(inv)
    if amount is None or not lines or (dec(inv.get("deposit_applied")) or ZERO) > 0:
        return None, []  # a deposit ties an invoice to its own PO
    rows, _ = _match_lines(lines, po)
    matched = [row for row in rows if row["po_line"] is not None]
    items = sorted((normalize_text(row["po_description"]), row["qty"]) for row in matched)
    drift = sum((row["drift"] for row in matched if row["drift"] > 0), ZERO)
    # Charges not on the PO, measured like a ledger row's: paid before tax, minus the PO lines'
    # value at PO prices, minus the price difference.
    values = sum((row["value"] for row in matched), ZERO)
    extra = amount - (dec(inv.get("tax_amount")) or ZERO) - values - drift
    pending = [{**r["review"]["entry"], "id": r.get("id"), "waiting": True} for r in waiting
               if ((r.get("review") or {}).get("entry") or {}).get("allocations") is not None
               and not (r.get("decision") or {}).get("po_inferred")]
    for row in posted + pending:
        other = seed.po_by_number(row.get("po_number"))
        if (other is None or other["number"] == po["number"] or row.get("kind") == "deposit"
                or (key is not None and norm_invoice_number(row.get("invoice_number")) == key)
                or dec(row.get("amount_payable")) is None or not same_money(row["amount_payable"], amount)):
            continue
        lines_by_number = {line["line"]: line for line in other["lines"]}
        their_items = sorted((normalize_text(lines_by_number[int(a["line"])]["description"]), dec(a["qty"]))
                             for a in row.get("allocations") or [] if int(a["line"]) in lines_by_number)
        their_drift = dec(row.get("price_drift")) or ZERO
        allocated = sum((dec(a["value"]) for a in row.get("allocations") or []), ZERO)
        # A waiting run's entry comes back from the database with its money as text.
        their_extra = dec(row["amount_payable"]) - (dec(row.get("tax_amount")) or ZERO) - allocated - their_drift
        if items and items == their_items and same_money(drift, their_drift) and same_money(extra, their_extra):
            message = (f"Possible re-bill: {_number(row)} ({money(row['amount_payable'])}, {_status_phrase(row)}) "
                       f"billed the same items for the same amount on {other['number']}; this invoice quotes "
                       f"{po['number']}.")
            return row, [finding("rebill_other_po", "hold", message, AP_CLERK,
                                 f"Compare the two side by side and ask the buyer ({_buyer_name(po)}) whether both "
                                 f"{other['number']} and {po['number']} were delivered. If it's the same delivery "
                                 "billed again, reject it and tell the vendor.")]
    return None, []


def _number(row: dict) -> str:
    return row.get("invoice_number") or "an invoice without a number"


def _is_waiting(record: dict) -> bool:
    """True for a run waiting for review (its decision, or the entry it would post), False
    for a ledger row: posted, so already billed."""
    return "amount_payable" not in record or bool(record.get("waiting"))


def _status_phrase(record: dict) -> str:
    """How an earlier invoice was handled, in the words both the headlines and the
    side-by-side table use: 'already on file', 'approved in run #4', ..."""
    if _is_waiting(record):
        return f"waiting for review in run #{record.get('id')}"
    if record.get("source") == "review":
        return f"approved on review in run #{record.get('run_id')}"
    if record.get("run_id"):
        return f"approved in run #{record['run_id']}"
    return "already on file"


def _record_status(record: dict) -> str:
    """The same phrase, capitalised, for the side-by-side table's Status row."""
    phrase = _status_phrase(record)
    return phrase[0].upper() + phrase[1:]


def _compare(inv: dict, po: dict | None, record: dict) -> list:
    """Rows of a two-column table: this invoice next to the earlier one."""
    earlier = {**(record.get("decision") or {}), **record}  # a waiting run keeps some fields in its decision
    rows = [("Invoice number", inv.get("invoice_number"), earlier.get("invoice_number")),
            ("Invoice date", inv.get("invoice_date"), earlier.get("invoice_date")),
            ("PO", po["number"] if po else inv.get("po_number"), earlier.get("po_number")),
            ("Service month", inv.get("service_month"), earlier.get("service_month")),
            ("Amount", money(payable(inv)), money(earlier.get("amount_payable", earlier.get("amount")))),
            ("Status", "This invoice", _record_status(record))]
    return [{"field": field, "this": mine, "other": theirs} for field, mine, theirs in rows]


# ---- stage "amounts": compare with the PO -----------------------------------------------------

def similarity(a, b) -> float:
    """0 to 1: the better of difflib's ratio and word overlap (Jaccard), on normalised text."""
    a, b = normalize_text(a), normalize_text(b)
    if not a or not b:
        return 0.0
    words_a, words_b = set(a.split()), set(b.split())
    jaccard = len(words_a & words_b) / len(words_a | words_b)
    return max(difflib.SequenceMatcher(None, a, b).ratio(), jaccard)


MATCH_SCORE = 0.5        # an invoice line must look this much like a PO line to count as it
MATCH_SCORE_PAIR = 0.3   # one line against a one-line PO: only "is it the same thing at all?"


def match_line(inv_line: dict, po_lines: list, only_pair: bool):
    """(PO line, score) for an invoice line, or (None, score) when no PO line is close enough.
    With one invoice line and a one-line PO there is no wrong line to pick, so a looser
    score is enough (vendors word things differently), but an unrelated charge such as
    an expedite fee (about 0.16 against the boxes) still doesn't count as the PO line."""
    score, best = max(((similarity(inv_line.get("description"), line["description"]), line)
                       for line in po_lines), key=lambda pair: pair[0])
    return (best, score) if score >= (MATCH_SCORE_PAIR if only_pair else MATCH_SCORE) else (None, score)


def _share(value: Decimal, unit_price: Decimal) -> Decimal:
    """value / unit_price, kept short: 7200 / 24000 = 0.3; 100 / 3 = 33.3333."""
    result = value / unit_price
    rounded = result.quantize(Decimal("0.0001"))
    return result if result == rounded else rounded


def _price_line(line: dict, po_line: dict):
    """(quantity, unit price, value at the PO price, price drift) of a matched invoice line."""
    qty, price, amount = dec(line.get("quantity")), dec(line.get("unit_price")), dec(line.get("amount"))
    po_price = po_line["unit_price"]
    if amount is None and qty is not None and price is not None:
        amount = (qty * price).quantize(CENT)
    if po_line["lump_sum"]:
        # Billed by value, as a share of the lump sum (a deposit or a final invoice). Billing
        # more than the whole lump sum is a price difference, which the tolerance may cover.
        value = amount if amount is not None else ZERO
        if value > po_price:
            return Decimal("1"), value, po_price, value - po_price
        return _share(value, po_price), price, value, ZERO
    if qty is None and amount is not None:  # derive a missing quantity or price from the amount
        qty = _share(amount, price or po_price)
    if price is None:
        price = amount / qty if amount is not None and qty else po_price
    qty = qty if qty is not None else ZERO
    return qty, price, (qty * po_price).quantize(CENT), ((price - po_price) * qty).quantize(CENT)


def check_amounts(inv: dict, vendor: dict | None, po: dict | None, ledger_rows) -> dict:
    """Seven rules, in order: the currency, every line is on the PO, the deposit, the PO
    balance, quantities, price tolerance and sales tax. Also proposes what an approval
    posts to the ledger."""
    if po is None:
        return skipped("There is no purchase order to compare with.")
    lines = _item_lines(inv)
    if not lines:
        return skipped("The invoice has no line items to compare.")
    ledger_rows = ledger_rows or []
    balance = po_balance(po, ledger_rows)
    po_lines = {line["line"]: line for line in balance["lines"]}

    findings = _currency(inv, po)                                         # 0. same currency
    rows, found = _match_lines(lines, po)                                 # 1. lines on the PO
    findings += found
    alloc = {}  # PO line number -> {"qty", "value"} this invoice uses
    for row in rows:
        if row["po_line"] is not None:
            use = alloc.setdefault(row["po_line"], {"qty": ZERO, "value": ZERO})
            use["qty"] += row["qty"]
            use["value"] += row["value"]
    deposit = dec(inv.get("deposit_applied")) or ZERO
    deposit_rows = [r for r in ledger_rows if r.get("po_number") == po["number"] and r.get("kind") == "deposit"]
    findings += _deposit(deposit, deposit_rows, po, alloc, po_lines)      # 2. deposit
    net = sum((row["value"] for row in rows if row["po_line"] is not None), ZERO) - deposit
    over_balance = _over_balance(net, deposit, deposit_rows, inv, vendor, po, balance)
    findings += over_balance                                              # 3. PO balance
    findings += _over_quantity(alloc, po_lines, po, bool(over_balance))   # 4. quantities
    tolerance, found = _tolerance(rows, po, ledger_rows, balance["total"])
    findings += found                                                     # 5. price tolerance
    findings += _sales_tax(inv, rows)                                     # 6. sales tax

    for row in rows:  # what is left on each PO line before and after this invoice
        if row["po_line"] is not None:
            line, use = po_lines[row["po_line"]], alloc[row["po_line"]]
            left, used = ("remaining_value", use["value"]) if line["lump_sum"] else ("remaining_qty", use["qty"])
            row["remaining_before"], row["remaining_after"] = line[left], line[left] - used
    remaining = balance["remaining_value"]
    details = {
        "po_number": po["number"], "inferred": bool(po.get("inferred")), "lines": rows,
        "po_total": balance["total"], "billed_before": balance["billed_value"],
        "remaining_before": remaining, "net_value": net, "remaining_after": remaining - net,
        "deposit_applied": deposit, "tax_amount": dec(inv.get("tax_amount")) or ZERO, "tolerance": tolerance,
        # What approving this invoice posts to the ledger: PO lines used, valued at PO prices, net of tax.
        "proposed_posting": {
            "allocations": [{"line": n, "qty": use["qty"], "value": use["value"]}
                            for n, use in sorted(alloc.items())],
            "price_drift": tolerance["drift"], "net_value": net},
    }
    matched = sum(1 for row in rows if row["po_line"] is not None)
    drift = f"; prices +{money(tolerance['drift'])} within tolerance" if tolerance["drift"] else ""
    ok_text = (f"{_plural(matched, 'line')} {'matches' if matched == 1 else 'match'} {po['number']}; "
               f"uses {money(net)} of the {money(remaining)} left{drift}.")
    return stage_result(findings, _summary(findings, ok_text), details)


def _currency(inv: dict, po: dict) -> list:
    """Rule 0: the invoice must be in the PO's currency (every PO here is in USD), or none
    of the amounts can be compared. An invoice that names no currency is taken as USD."""
    currency = inv.get("currency")
    if not currency or currency == seed.CURRENCY:
        return []
    return [finding("currency_mismatch", "hold", f"Billed in {currency}, but {po['number']} is in {seed.CURRENCY}.",
                    AP_CLERK, f"Ask the vendor to reissue the invoice in {seed.CURRENCY}.")]


def _match_lines(lines: list, po: dict):
    """Rule 1: each invoice line must match a PO line; matched lines are priced at the PO price."""
    rows, findings = [], []
    only_pair = len(lines) == 1 and len(po["lines"]) == 1
    for line in lines:
        po_line, score = match_line(line, po["lines"], only_pair)
        description = line.get("description") or "A line without a description"
        amount = _line_amount(line)  # as printed, else quantity × unit price, as the verify stage reads it
        if po_line is None:
            credit = amount is not None and amount < 0  # a discount or credit line
            findings.append(finding(
                "charge_not_on_po", "hold",
                f"{description} ({money(amount)}) isn't on {po['number']}. " + (
                    "A credit that isn't on the PO needs the buyer to confirm it." if credit else
                    "Tolerance covers small price changes, not charges nobody ordered."),
                BUYER, f"Ask the buyer ({_buyer_name(po)}) if it was agreed. If yes, amend the PO; "
                       "if not, ask the vendor to reissue without it."))
            rows.append({"description": description, "po_line": None, "amount": amount, "score": round(score, 2)})
            continue
        qty, price, value, drift = _price_line(line, po_line)
        rows.append({"description": description, "po_line": po_line["line"],
                     "po_description": po_line["description"], "lump_sum": po_line["lump_sum"],
                     "qty": qty, "unit_price": price, "po_price": po_line["unit_price"], "amount": amount,
                     "value": value, "drift": drift, "score": round(score, 2)})
    return rows, findings


def _deposit(deposit: Decimal, deposit_rows: list, po: dict, alloc: dict, po_lines: dict) -> list:
    """Rule 2: a deposit deducted on the invoice must equal the deposits we paid on this PO.
    It is also taken off this invoice's allocations, so deposit + final invoice bill the PO once."""
    if deposit <= 0:
        return []
    paid = sum((dec(r["amount_payable"]) for r in deposit_rows), ZERO)
    refs = ", ".join(r["invoice_number"] for r in deposit_rows)
    if deposit_rows and same_money(deposit, paid):
        found = finding("deposit_matches", "note",
                        f"Deposit {refs} ({money(paid)}) deducted — matches our records.")
        # take it off the PO lines the deposit was booked against
        cuts = [(a["line"], dec(a["value"])) for r in deposit_rows for a in r["allocations"]]
    else:
        records = (f"our records show {money(paid)} of deposits on {po['number']} ({refs})" if deposit_rows
                   else f"no deposit was ever billed on {po['number']}")
        found = finding("deposit_mismatch", "hold", f"Deducts a deposit of {money(deposit)}, but {records}.",
                        AP_CLERK, "Ask the vendor which deposit this is; get a corrected invoice if it's wrong.")
        biggest = max(alloc, key=lambda n: alloc[n]["value"], default=None)  # no booking to follow
        cuts = [(biggest, deposit)] if biggest is not None else []
    for line_number, value in cuts:
        if line_number in alloc:
            use = alloc[line_number]
            use["value"] -= value
            use["qty"] = _share(use["value"], po_lines[line_number]["unit_price"])
    return [found]


def _over_balance(net, deposit, deposit_rows, inv, vendor, po, balance) -> list:
    """Rule 3: this invoice (net of tax and deposit, at PO prices) must fit in what is left on the PO."""
    remaining = balance["remaining_value"]
    if net <= remaining + CENT:
        return []
    before_tax = " before tax" if (dec(inv.get("tax_amount")) or ZERO) > 0 else ""
    left = f"only {money(remaining)} is left" if remaining > 0 else "nothing is left"
    message = f"Asks for {money(net)}{before_tax}, but {left} on {po['number']}"
    paid = sum((dec(r["amount_payable"]) for r in deposit_rows), ZERO)
    # The classic: a final invoice that forgets the deposit, and would fit if it took it off.
    if deposit_rows and deposit == 0 and net - paid <= remaining + CENT:
        refs = ", ".join(r["invoice_number"] for r in deposit_rows)
        message += f" — deposit {refs} ({money(paid)}) was already billed."
        next_step = (f"Ask {_short_name(vendor)} for a corrected final invoice net of the deposit "
                     f"({money(remaining)}).")
    else:
        if balance["billed_value"] > 0:
            message += f" — {money(balance['billed_value'])} was already billed on earlier invoices"
        message += "."
        next_step = (f"Ask {_short_name(vendor)} for a corrected invoice, or ask the buyer ({_buyer_name(po)}) "
                     "whether the PO should be increased.")
    return [finding("over_balance", "hold", message, AP_CLERK, next_step)]


def _over_quantity(alloc: dict, po_lines: dict, po: dict, over_balance: bool) -> list:
    """Rule 4: already billed + this invoice must not exceed what each PO line ordered."""
    findings = []
    next_step = "Ask the vendor for a corrected invoice, or the buyer whether more was ordered."
    for line_number, use in sorted(alloc.items()):
        line = po_lines[line_number]
        if line["lump_sum"]:
            # No unit count, so compare value. Skipped when the PO balance check (rule 3)
            # already caught the same overbilling.
            if not over_balance and use["value"] > line["remaining_value"] + CENT:
                findings.append(finding("over_quantity", "hold",
                                        f"{line['description']}: bills {money(use['value'])}, but only "
                                        f"{money(line['remaining_value'])} of this line is left on "
                                        f"{po['number']}.", AP_CLERK, next_step))
        elif use["qty"] > line["remaining_qty"]:
            findings.append(finding("over_quantity", "hold",
                                    f"Bills {qty_text(use['qty'])} × {line['description']}, but only "
                                    f"{qty_text(line['remaining_qty'])} of {qty_text(line['qty'])} ordered are "
                                    f"left on {po['number']}.", AP_CLERK, next_step))
    return findings


def extras_posted(po_number: str, ledger_rows) -> Decimal:
    """Charges a reviewer accepted above the PO lines' value on this PO, other than price
    drift (an approved rush fee, say): per posted invoice, paid before tax minus the PO
    lines' value minus the drift, never below zero. Deposit rows bill no PO lines and are
    left out."""
    total = ZERO
    for row in ledger_rows or []:
        if row.get("po_number") != po_number or row.get("kind") == "deposit":
            continue
        paid = (dec(row.get("amount_payable")) or ZERO) - (dec(row.get("tax_amount")) or ZERO)
        value = sum((dec(a["value"]) for a in row.get("allocations") or []), ZERO)
        total += max(ZERO, paid - value - (dec(row.get("price_drift")) or ZERO))
    return total


def _tolerance(rows: list, po: dict, ledger_rows: list, po_total: Decimal):
    """Rule 5: unit prices above the PO are accepted up to the lower of 3% of the PO total
    and $250, once per PO. What earlier invoices on the PO already used is gone: the price
    drift they posted, and any charge a reviewer accepted above the PO lines (extras_posted).
    The review guard uses the same allowance, so there is one tolerance. Only higher prices
    count: a cheaper line doesn't make room for a dearer one.
    Returns (tolerance details, findings)."""
    limit = min(seed.TOLERANCE_PCT / 100 * po_total, seed.TOLERANCE_CAP).quantize(CENT)
    used = sum((dec(r.get("price_drift")) or ZERO for r in ledger_rows if r.get("po_number") == po["number"]),
               ZERO) + extras_posted(po["number"], ledger_rows)
    dearer = [row for row in rows if row["po_line"] is not None and row["drift"] > 0]
    drift = sum((row["drift"] for row in dearer), ZERO)
    details = {"limit": limit, "used_before": used, "allowed": limit - used, "drift": drift}
    if not dearer:
        return details, []
    what = (f"Unit price {money(dearer[0]['unit_price'])} vs {money(dearer[0]['po_price'])} on {po['number']}"
            if len(dearer) == 1 else f"{len(dearer)} lines priced above {po['number']}")
    if drift <= limit - used + CENT:
        room = (f"the {money(limit)} tolerance" if used == 0
                else f"the {money(limit - used)} left of the {money(limit)} tolerance")
        return details, [finding("price_within_tolerance", "note",
                                 f"{what} (+{money(drift)} in total), inside {room}.")]
    spent = f" ({money(used)} already used on earlier invoices)" if used > 0 else ""
    return details, [finding("price_over_tolerance", "hold",
                             f"{what} (+{money(drift)} in total), over the {money(limit)} tolerance{spent}.",
                             BUYER, f"Ask the buyer ({_buyer_name(po)}) to approve the new price and amend "
                                    "the PO, or ask the vendor to bill at the PO price.")]


# Every delivery address in this demo is in Texas, where sales tax is 6.25% (state) plus
# at most 2% (local). More than that on the subtotal can only be a billing error.
MAX_TAX_RATE = Decimal("8.25")


def _sales_tax(inv: dict, rows: list) -> list:
    """Rule 6: sales tax is billed on top of the PO (PO amounts are net of tax), so it is a
    note, unless it is more than the highest Texas rate allows."""
    tax = dec(inv.get("tax_amount")) or ZERO
    if tax <= 0:
        return []
    base = dec(inv.get("subtotal")) or sum((row.get("amount") or ZERO for row in rows), ZERO)
    if base > 0 and tax > base * MAX_TAX_RATE / 100 + CENT:
        rate = qty_text((tax / base * 100).quantize(CENT))
        return [finding("tax_over_rate", "hold",
                        f"Sales tax {money(tax)} is {rate}% of {money(base)}, more than the {MAX_TAX_RATE}% "
                        "maximum rate in Texas.", AP_CLERK, "Ask the vendor for a corrected invoice.")]
    rate = f" ({qty_text((tax / base * 100).quantize(CENT))}% of {money(base)})" if base > 0 else ""
    return [finding("sales_tax", "note",
                    f"Sales tax {money(tax)} billed separately{rate}; PO amounts are net of tax.")]


# ---- stage "decision" -------------------------------------------------------------------------

SAME_VENDOR_PO = "Every invoice is paid against an open purchase order of the same vendor."
# The rule behind each headline, shown as the decision's reason.
RULES = {
    "unreadable_file": "Only a PDF that opens normally, isn't password-protected and is within the page "
                       "limit can be processed.",
    "not_invoice": "Only invoices are paid; statements, quotes, receipts and credit notes are filed.",
    "read_failed": "The invoice couldn't be read, so none of the checks could run.",
    "read_incomplete": "Vendor, invoice number, total and line items, each with an amount, must be read "
                       "before an invoice can be checked.",
    "read_unreadable": "Fields that are printed but illegible are never guessed.",
    "arithmetic": "Lines, subtotal, tax and total must add up within a cent, and the amount asked for must "
                  "equal the lines plus tax minus any deposit.",
    "read_unverified": "On a digital PDF, the invoice number and total must appear in the file's own text.",
    "missing_invoice_number": "Without an invoice number, a duplicate payment can't be ruled out.",
    "vendor_unknown": "Only vendors on the approved list are paid.",
    "duplicate_exact": "Each invoice number from a vendor is paid once.",
    "duplicate_pending": "Each invoice number from a vendor is paid once.",
    "duplicate_possible": "A monthly PO is billed once per month, and a one-off PO isn't billed the same "
                          "amount twice.",
    "rebill_other_po": "The same goods are paid once: the same items for the same amount on another PO "
                       "need a person to confirm both deliveries.",
    "period_missing": "A monthly PO is billed once per month, so the invoice must say which month it covers.",
    "po_not_found": SAME_VENDOR_PO, "po_vendor_mismatch": SAME_VENDOR_PO,
    "po_closed": SAME_VENDOR_PO, "po_missing": SAME_VENDOR_PO,
    "invoice_before_po": "An invoice can't be dated before the purchase order it bills.",
    "period_outside_po": "A monthly PO pays only for the months of its service period.",
    "currency_mismatch": f"An invoice is paid in the currency of its PO ({seed.CURRENCY}).",
    "deposit_mismatch": "A deducted deposit must match the deposit we actually paid.",
    "charge_not_on_po": "Every charge must be on the PO; the price tolerance never covers new charges.",
    "over_balance": "An invoice can't take a PO past its total.",
    "over_quantity": "An invoice can't bill more than the PO ordered.",
    "price_over_tolerance": (f"Price changes are accepted up to {seed.TOLERANCE_PCT}% of the PO total or "
                             f"{money(seed.TOLERANCE_CAP)}, whichever is lower, once per PO."),
    "tax_over_rate": f"Sales tax can't be more than {MAX_TAX_RATE}% of the subtotal, the highest rate in Texas.",
}


def decide(results, inv: dict | None, vendor: dict | None, po: dict | None) -> dict:
    """Any reject -> rejected; else any hold -> needs_review; else approved.
    The headline is the most important finding (PRIORITY order) and the reason is the rule
    behind it. `results` holds the StageResults (dict by stage key, or a list).
    "Approved" means cleared for payment, not paid."""
    inv = inv or {}
    stage_results = results.values() if isinstance(results, dict) else results
    findings = [f for result in stage_results if result for f in result.get("findings") or []]
    rejects = sorted((f for f in findings if f["severity"] == "reject"), key=_priority)
    holds = sorted((f for f in findings if f["severity"] == "hold"), key=_priority)
    notes = [f for f in findings if f["severity"] == "note"]

    if rejects or holds:
        # A rejected invoice is headlined by why it was rejected, even if a hold ranks higher.
        status = "rejected" if rejects else "needs_review"
        top = (rejects or holds)[0]
        others = [f for f in rejects + holds if f is not top]
        more = f" Also {_plural(len(others), 'more issue')} below." if others else ""
        code, headline, reason = top["code"], top["message"], RULES.get(top["code"], "") + more
        owner, next_step = top["owner"], top["next_step"]
    else:
        status, code, others = "approved", None, []
        headline = f"Matches {po['number']} line by line." if po else "All checks passed."
        if po and any(f["code"] == "price_within_tolerance" for f in notes):
            headline = f"Matches {po['number']}, with a price difference inside the tolerance."
        # The notes explain the approval; "this file was run before" is history, not a reason.
        reason = (" ".join(f["message"] for f in notes if f["code"] != "same_file")
                  or "Approved vendor, open PO, no duplicate, amounts within the PO.")
        owner, next_step = AP_CLERK, "Include it in the next payment run (payment happens in another system)."

    return {
        "status": status, "code": code, "headline": headline, "reason": reason,
        "owner": owner, "next_step": next_step,
        "amount": None if code == "not_invoice" else payable(inv),  # nothing is payable from a non-invoice
        "currency": inv.get("currency") or seed.CURRENCY,
        "vendor": vendor["name"] if vendor else inv.get("vendor_name"),
        "vendor_id": vendor["id"] if vendor else None,
        "invoice_number": inv.get("invoice_number"),
        "invoice_date": inv.get("invoice_date"),
        "service_month": inv.get("service_month"),
        "po_number": po["number"] if po else norm_po_number(inv.get("po_number")),
        "po_inferred": bool(po and po.get("inferred")),
        "other_findings": others,
        "notes": notes,
        "not_checked": list(NOT_CHECKED),
        "posted": False,  # the pipeline sets True once it has posted to the ledger
    }
