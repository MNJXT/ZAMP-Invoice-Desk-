"""Edge cases of the rules, end to end where it matters:

- a line read without an amount (and nothing to work one out from) holds the invoice, and the amount
  asked for must equal the lines + tax - deposit; a row with no amount is a no-charge row when the
  other lines already make up the invoice;
- the same-month and same-amount checks also compare invoices waiting for review;
- the same items for the same amount on another PO of the vendor is held as a possible re-bill,
  comparing runs waiting for review too, and measuring charges not on the PO the same way on both sides;
- dates: an invoice dated before its PO, or a month outside a monthly PO's period, is held, and only
  real dates are compared;
- a charge accepted on review uses up the same once-per-PO tolerance in the rules as in the review
  guard, and the guard measures a price rise as the rules do (dearer lines only);
- the amounts stage values a line like the verify stage (as printed, else qty x unit price);
- the headlines and the side-by-side table describe an earlier invoice in the same words
  ("waiting for review", "already on file");
- approving a held run re-runs the duplicate checks.

The scripted demo outcomes are unchanged (test_checks.test_demo_sequence_through_the_rules and
test_pipeline.test_demo_sequence), and the end-to-end tests here also run the Corwin pair in the
other order.
"""
from decimal import Decimal as D

from test_checks import (BOX, CORWIN, FITOUT, MERROW, QUILLON, TARNVALE, VENDORS, codes, duplicates, invoice,
                         line, opening_ledger, posted, single_line_invoice)
from test_pipeline import client, corwin_invoice_pdf, outcome, run_pdf, run_sample  # noqa: F401  (client: fixture)

from app import checks, db, pipeline, seed

TILWORTH = VENDORS["V-1007"]
FREIGHT = "Freight, Dallas DC to Austin stores (November)"


def merrow(month, number="MF-1179", date="2026-11-25"):
    return single_line_invoice(f"Facility cleaning, Austin HQ - {month}", "1", "4500.00", number, "PO-3301",
                               vendor_name="Merrow Facilities Services", service_month=month, invoice_date=date)


def waiting(run_id, number, po_number, amount, month=None, vendor=MERROW, inferred=False, epoch=1):
    """A run waiting for review, as db.runs_with_open_review() returns it."""
    return {"id": run_id, "invoice_number": number, "epoch": epoch, "po_number": po_number, "amount": amount,
            "decision": {"vendor_id": vendor["id"], "po_number": po_number, "amount": amount,
                         "service_month": month, "invoice_date": "2026-11-25", "po_inferred": inferred}}


def as_text(value):
    """Money and quantities the way a saved review entry holds them (db.jsonable): text."""
    if isinstance(value, dict):
        return {k: as_text(v) for k, v in value.items()}
    if isinstance(value, list):
        return [as_text(v) for v in value]
    return str(value) if isinstance(value, D) else value


def waiting_entry(run_id, row, inferred=False):
    """A run waiting for review whose saved ledger entry is `row` (a posted() row), as
    db.runs_with_open_review() returns it: the entry's money is text."""
    vendor = VENDORS[row["vendor_id"]]
    base = waiting(run_id, row["invoice_number"], row["po_number"], str(row["amount_payable"]), vendor=vendor,
                   inferred=inferred)
    entry = {k: v for k, v in row.items() if k not in ("source", "run_id")}
    return {**base, "review": {"status": "open", "entry": as_text(entry)}}


# ---- (a) a line without an amount; what is asked for must follow from the lines ------------

def test_a_line_without_an_amount_holds_instead_of_counting_as_zero():
    # The probe that was approved: $50,000 asked on PO-4418, one line with no amount or quantity.
    inv = invoice(vendor_name="Tarn & Vale Interiors LLC", invoice_number="TV-2199", po_number="PO-4418",
                  lines=[{"description": FITOUT, "quantity": None, "unit_price": None, "amount": None}],
                  subtotal=D("50000.00"), tax_amount=D("0"), total=D("50000.00"), amount_due=D("50000.00"))
    result = checks.check_reading(inv, None)
    assert (result["result"], codes(result)) == ("hold", ["read_incomplete"])
    assert result["findings"][0]["message"] == "The reader couldn't find the amount on line 1."
    decision = checks.decide({"verify": result}, inv, TARNVALE, seed.po_by_number("PO-4418"))
    assert (decision["status"], decision["code"]) == ("needs_review", "read_incomplete")
    assert decision["reason"] == ("Vendor, invoice number, total and line items, each with an amount, must be "
                                  "read before an invoice can be checked.")


def test_several_lines_without_an_amount_are_listed_together():
    lines = invoice()["lines"]
    inv = invoice(lines=[lines[0], dict(lines[1], amount=None, quantity=None), dict(lines[2], amount=None,
                                                                                    unit_price=None)])
    found = checks.check_reading(inv, None)["findings"]
    assert [f["message"] for f in found if f["code"] == "read_incomplete"] == [
        "The reader couldn't find the amounts on lines 2 and 3."]


def test_a_line_amount_can_be_worked_out_from_quantity_and_price():
    lines = invoice()["lines"]
    inv = invoice(lines=[lines[0], dict(lines[1], amount=None), lines[2]])  # 120 x $14.00 = $1,680.00
    result = checks.check_reading(inv, None)
    assert result["result"] == "ok" and result["details"]["lines_total"] == D("4460.00")
    # ...and the worked-out amount is held to the subtotal like a printed one.
    short = invoice(lines=[lines[0], dict(lines[1], amount=None, quantity=D("100")), lines[2]])
    assert codes(checks.check_reading(short, None)) == ["arithmetic"]


def test_an_unreadable_lines_field_is_not_also_reported_as_missing_amounts():
    inv = invoice(lines=[{"description": "Brochures", "quantity": None, "unit_price": None, "amount": None}],
                  unreadable_fields=["lines"])
    assert codes(checks.check_reading(inv, None)) == ["read_unreadable"]


def test_payable_must_equal_lines_plus_tax_minus_deposit():
    assert checks._payable_problem(invoice(), D("4460.00")) == []
    assert checks._payable_problem(invoice(), D("4460.01")) == []  # within a cent
    assert checks._payable_problem(invoice(), D("4000.00")) == [
        "lines $4,000.00 + tax $367.95 - deposit $0.00 = $4,367.95, but the invoice asks for $4,827.95"]
    final = dict(single_line_invoice(FITOUT, "1", "24000.00", "TV-2144", "PO-4418"),
                 deposit_applied=D("7200.00"), amount_due=D("16800.00"))
    assert checks._payable_problem(final, D("24000.00")) == []
    # A deposit with no amount due is read_incomplete's to report, not this check's.
    assert checks._payable_problem(dict(final, amount_due=None), D("24000.00")) == []


# ---- (b) waiting reviews count; a re-bill on another PO is held ----------------------------

def test_second_bill_for_a_month_that_is_waiting_for_review():
    # November is waiting for review in run #7 (no November invoice is posted yet).
    result = duplicates(merrow("2026-11", "MF-1190"), MERROW, seed.po_by_number("PO-3301"), opening_ledger(),
                        [waiting(7, "MF-1187", "PO-3301", "4500.00", "2026-11")])
    assert (result["result"], codes(result)) == ("hold", ["duplicate_possible"])
    assert result["findings"][0]["message"] == ("Second bill for November 2026: MF-1187 ($4,500.00, waiting for "
                                                "review in run #7) covers the same month on PO-3301.")
    rows = {row["field"]: row["other"] for row in result["details"]["compare"]}
    assert rows["Status"] == "Waiting for review in run #7" and rows["Service month"] == "2026-11"
    assert result["summary"].startswith("Second bill for November 2026")


def test_a_posted_bill_is_named_before_a_waiting_one():
    result = duplicates(merrow("2026-10", "MF-1190"), MERROW, seed.po_by_number("PO-3301"), opening_ledger(),
                        [waiting(7, "MF-1179", "PO-3301", "4500.00", "2026-10")])
    assert result["findings"][0]["message"].startswith("Second bill for October 2026: MF-1160 ($4,500.00, "
                                                       "already on file)")


def test_second_copy_without_a_number_while_the_first_waits():
    # Tilworth's freight bill twice, both without a number: the first is waiting for review.
    inv = single_line_invoice(FREIGHT, "1", "2790.00", None, "PO-6035", vendor_name="Tilworth Logistics LLC")
    first = waiting(12, None, "PO-6035", "2790.00", vendor=TILWORTH)
    result = duplicates(inv, TILWORTH, seed.po_by_number("PO-6035"), opening_ledger(), [first])
    assert codes(result) == ["duplicate_possible"]
    # Nothing is billed yet: the headline says it is waiting.
    assert result["findings"][0]["message"] == ("Same amount already waiting for review on PO-6035: an invoice "
                                                "without a number ($2,790.00, waiting for review in run #12) asked "
                                                "for exactly this much.")


def test_waiting_reviews_that_cannot_count():
    po = seed.po_by_number("PO-3301")
    inv = merrow("2026-11", "MF-1190")
    # A review from before a reset, a review whose PO was only a guess, another month, another vendor.
    for review in (waiting(7, "MF-1187", "PO-3301", "4500.00", "2026-11", epoch=0),
                   waiting(7, "MF-1187", "PO-3301", "4500.00", "2026-11", inferred=True),
                   waiting(7, "MF-1187", "PO-3301", "4500.00", "2026-12"),
                   waiting(7, "MF-1187", "PO-3301", "4500.00", "2026-11", vendor=QUILLON)):
        assert codes(duplicates(inv, MERROW, po, opening_ledger(), [review])) == [], review
    # A waiting review without an amount (its reading failed) is skipped, not a crash.
    freight = single_line_invoice(FREIGHT, "1", "2790.00", "TL-2", "PO-6035")
    assert codes(duplicates(freight, TILWORTH, seed.po_by_number("PO-6035"), [],
                            [waiting(3, "TL-1", "PO-6035", None, vendor=TILWORTH)])) == []


def test_the_same_items_billed_again_on_another_po_are_a_possible_rebill():
    # CS-7731 (100 bundles at $102.40 on PO-5112) was approved in run #4; the same bill comes
    # back as CS-7731A quoting PO-5107. "CS7731A" doesn't normalise to "CS7731".
    cs_7731 = posted(CORWIN, "CS-7731", "PO-5112", "10240.00", qty="100", value="10000.00", drift="240.00", run_id=4)
    inv = single_line_invoice(BOX, "100", "102.40", "CS-7731A", "PO-5107", vendor_name="Corwin Supply Co.")
    result = duplicates(inv, CORWIN, seed.po_by_number("PO-5107"), opening_ledger() + [cs_7731])
    assert (result["result"], codes(result)) == ("hold", ["rebill_other_po"])
    found = result["findings"][0]
    assert found["message"] == ("Possible re-bill: CS-7731 ($10,240.00, approved in run #4) billed the same items "
                                "for the same amount on PO-5112; this invoice quotes PO-5107.")
    assert (found["owner"], found["next_step"]) == ("AP clerk", (
        "Compare the two side by side and ask the buyer (Sam Okafor) whether both PO-5112 and PO-5107 were "
        "delivered. If it's the same delivery billed again, reject it and tell the vendor."))
    rows = {row["field"]: row for row in result["details"]["compare"]}
    assert (rows["PO"]["this"], rows["PO"]["other"]) == ("PO-5107", "PO-5112")
    decision = checks.decide({"duplicates": result}, inv, CORWIN, seed.po_by_number("PO-5107"))
    assert (decision["status"], decision["code"]) == ("needs_review", "rebill_other_po")
    assert decision["reason"] == ("The same goods are paid once: the same items for the same amount on another PO "
                                  "need a person to confirm both deliveries.")


def test_the_corwin_pair_is_not_a_rebill_in_either_order():
    # The demo pair: same vendor, same $10,240.00, two POs, two deliveries, but not the same
    # items: CS-7702 is 100 bundles at the PO price plus a $240 expedite fee that isn't on the
    # PO; CS-7731 is 100 bundles at $102.40 (a $240 price difference).
    cs_7702 = dict(posted(CORWIN, "CS-7702", "PO-5107", "10240.00", qty="100", value="10000.00", run_id=3),
                   source="review")  # approved on review: the fee is paid, but not allocated to the PO
    cs_7731 = posted(CORWIN, "CS-7731", "PO-5112", "10240.00", qty="100", value="10000.00", drift="240.00", run_id=4)
    inv_7731 = single_line_invoice(BOX, "100", "102.40", "CS-7731", "PO-5112", vendor_name="Corwin Supply Co.")
    inv_7702 = invoice(vendor_name="Corwin Supply Co.", invoice_number="CS-7702", po_number="PO-5107",
                       lines=[line(BOX, "100", "100.00", "10000.00"),
                              line("Expedite fee - rush production and dispatch", "1", "240.00", "240.00")],
                       subtotal=D("10240.00"), tax_amount=D("0"), total=D("10240.00"), amount_due=D("10240.00"))
    assert codes(duplicates(inv_7731, CORWIN, seed.po_by_number("PO-5112"), opening_ledger() + [cs_7702])) == []
    assert codes(duplicates(inv_7702, CORWIN, seed.po_by_number("PO-5107"), opening_ledger() + [cs_7731])) == []
    # Waiting runs are compared too (through the entry an approval would post), and the pair
    # still differs while either one waits: a fee against a price difference.
    assert codes(duplicates(inv_7731, CORWIN, seed.po_by_number("PO-5112"), opening_ledger(),
                            [waiting_entry(3, cs_7702)])) == []
    assert codes(duplicates(inv_7702, CORWIN, seed.po_by_number("PO-5107"), opening_ledger(),
                            [waiting_entry(4, cs_7731)])) == []


def test_a_rebill_needs_the_same_items_and_amount():
    cs_7731 = posted(CORWIN, "CS-7731", "PO-5112", "10240.00", qty="100", value="10000.00", drift="240.00", run_id=4)
    po = seed.po_by_number("PO-5107")
    fewer = single_line_invoice(BOX, "50", "102.40", "CS-7740", "PO-5107", vendor_name="Corwin Supply Co.")
    at_po_price = single_line_invoice(BOX, "102.4", "100.00", "CS-7741", "PO-5107", vendor_name="Corwin Supply Co.")
    for inv in (fewer, at_po_price):
        assert codes(duplicates(inv, CORWIN, po, opening_ledger() + [cs_7731])) == [], inv["invoice_number"]
    # A guessed PO is too weak to hold it: a note for the buyer, like the other possible duplicates.
    copy = single_line_invoice(BOX, "100", "102.40", "CS-7731A", None, vendor_name="Corwin Supply Co.")
    result = duplicates(copy, CORWIN, {**po, "inferred": True}, opening_ledger() + [cs_7731])
    assert (result["result"], codes(result)) == ("note", ["rebill_other_po"])


# ---- (c) dates and service periods ---------------------------------------------------------

def test_an_invoice_dated_before_its_po_holds_for_the_buyer():
    inv = merrow("2026-11", "MF-1199", date="1999-11-30")
    result, po = checks.find_po(inv, MERROW, opening_ledger())
    assert po["number"] == "PO-3301" and (result["result"], codes(result)) == ("hold", ["invoice_before_po"])
    found = result["findings"][0]
    assert found["message"] == "Dated November 30, 1999, before PO-3301 was raised on September 25, 2026."
    assert (found["owner"], found["next_step"]) == ("Buyer", (
        "Ask the buyer (Priya Nair) whether this was ordered before PO-3301 existed. If the date is wrong, ask "
        "the vendor for a corrected invoice."))
    assert result["summary"] == found["message"]
    decision = checks.decide({"po": result}, inv, MERROW, po)
    assert decision["reason"] == "An invoice can't be dated before the purchase order it bills."


def test_a_month_outside_the_monthly_po_holds():
    for month, text in (("2027-11", "November 2027"), ("2026-09", "September 2026")):
        result, _ = checks.find_po(merrow(month, "MF-1199", date="2026-12-01"), MERROW, opening_ledger())
        assert codes(result) == ["period_outside_po"]
        assert result["findings"][0]["message"] == (f"Bills for {text}, but PO-3301 covers October 2026 to "
                                                    "September 2027.")
        assert result["findings"][0]["owner"] == "Buyer"
    for month in ("2026-10", "2027-09"):  # the first and the last month of the period
        assert codes(checks.find_po(merrow(month), MERROW, opening_ledger())[0]) == []


def test_dates_that_were_not_read_in_full_are_not_compared():
    for date in (None, "", "30/11/1999", "sometime in 1999"):
        assert codes(checks.find_po(merrow("2026-11", date=date), MERROW, opening_ledger())[0]) == [], date
    assert codes(checks.find_po(merrow("Nov 2027"), MERROW, opening_ledger())[0]) == []
    # A one-off PO has no service period; the same day as the PO is fine.
    same_day = invoice(invoice_date="2026-10-20")
    assert codes(checks.find_po(same_day, VENDORS["V-1001"], opening_ledger())[0]) == []


# ---- the rule list and the wording ---------------------------------------------------------

def test_every_hold_and_reject_has_a_rule_sentence():
    assert len(checks.PRIORITY) == len(set(checks.PRIORITY)) == 27
    assert set(checks.RULES) == set(checks.PRIORITY)
    order = checks.PRIORITY
    assert order.index("duplicate_possible") < order.index("rebill_other_po") < order.index("period_missing")
    assert order.index("po_missing") < order.index("invoice_before_po") < order.index("period_outside_po") \
        < order.index("currency_mismatch")


def test_headline_and_table_describe_the_earlier_invoice_alike():
    review_row = dict(posted(CORWIN, "CS-7731", "PO-5112", "10240.00", run_id=9), source="review")
    for record, phrase in ((opening_ledger()[1], "already on file"),
                           (posted(CORWIN, "CS-7731", "PO-5112", "10240.00", run_id=4), "approved in run #4"),
                           (review_row, "approved on review in run #9"),
                           (waiting(7, "MF-1187", "PO-3301", "4500.00"), "waiting for review in run #7")):
        assert checks._status_phrase(record) == phrase
        assert checks._record_status(record) == phrase[0].upper() + phrase[1:]
    result = duplicates(merrow("2026-10"), MERROW, seed.po_by_number("PO-3301"), opening_ledger())
    rows = {row["field"]: row["other"] for row in result["details"]["compare"]}
    assert "already on file" in result["findings"][0]["message"] and rows["Status"] == "Already on file"


def test_no_sample_trips_a_new_rule():
    from test_checks import invoice_from_sample
    from app.sample_data import SAMPLES
    for sample in SAMPLES:
        inv = invoice_from_sample(sample)
        _, vendor = checks.match_vendor(inv)
        result, po = checks.find_po(inv, vendor, opening_ledger())
        assert not {"invoice_before_po", "period_outside_po"} & set(codes(result)), sample["id"]
        assert "read_incomplete" not in codes(checks.check_reading(inv, None)) or not sample["lines"], sample["id"]


# ---- end to end through the API --------------------------------------------------------------

def test_corwin_pair_with_cs_7702_approved_on_review_first(client):  # noqa: F811
    held = run_sample(client, "corwin-7702")
    assert outcome(held) == ("needs_review", "charge_not_on_po")
    response = client.post(f"/api/runs/{held['id']}/review",
                           json={"action": "approve", "note": "Rush fee agreed", "reviewer": "Test"})
    assert response.status_code == 200
    assert outcome(run_sample(client, "corwin-7731")) == ("approved", None)


def test_second_tilworth_copy_while_the_first_waits_is_flagged(client):  # noqa: F811
    first = run_sample(client, "tilworth-nov")
    assert outcome(first) == ("needs_review", "missing_invoice_number")
    second = run_sample(client, "tilworth-nov")
    assert outcome(second) == ("needs_review", "missing_invoice_number")
    other = [f["code"] for f in second["decision"]["other_findings"]]
    assert other == ["duplicate_possible"]
    assert second["decision"]["other_findings"][0]["message"] == (
        f"Same amount already waiting for review on PO-6035: an invoice without a number ($2,790.00, waiting "
        f"for review in run #{first['id']}) asked for exactly this much.")


# ---- tolerance on review, re-bills, no-charge rows and approval re-checks ----------------------

BROCHURE = "Tri-fold brochure, A4, 150gsm gloss"
RUSH = "Rush fee - weekend print run"


def reviewed(row, run_id):
    """A ledger row posted by an approval on review in run #run_id."""
    return dict(row, source="review", run_id=run_id)


# (1) one tolerance

def test_extras_posted_is_zero_on_the_opening_ledger():
    for po in seed.PURCHASE_ORDERS:
        assert checks.extras_posted(po["number"], opening_ledger()) == 0, po["number"]


def test_a_charge_accepted_on_review_uses_up_the_tolerance_in_the_rules():
    # PO-8812's tolerance is $133.80 (3% of $4,460.00). INV-40001 billed 200 brochures plus a
    # $130.00 rush fee and was approved on review; INV-40002 bills the other 200 at $7.16 (+$132.00).
    fee_row = reviewed(posted(VENDORS["V-1001"], "INV-40001", "PO-8812", "1430.00", qty="200", value="1300.00"), 3)
    assert checks.extras_posted("PO-8812", opening_ledger() + [fee_row]) == D("130.00")
    inv = single_line_invoice(BROCHURE, "200", "7.16", "INV-40002", "PO-8812")
    result = checks.check_amounts(inv, VENDORS["V-1001"], seed.po_by_number("PO-8812"), opening_ledger() + [fee_row])
    assert codes(result) == ["price_over_tolerance"]
    assert result["findings"][0]["message"] == (
        "Unit price $7.16 vs $6.50 on PO-8812 (+$132.00 in total), over the $133.80 tolerance ($130.00 already "
        "used on earlier invoices).")
    tolerance = result["details"]["tolerance"]
    assert (tolerance["used_before"], tolerance["allowed"]) == (D("130.00"), D("3.80"))
    # The review guard reads the same allowance, and takes the fee off only once.
    assert pipeline._tolerance_left(seed.po_by_number("PO-8812"), opening_ledger() + [fee_row]) == D("3.80")


def test_tolerance_left_never_goes_below_zero():
    over = reviewed(posted(VENDORS["V-1001"], "INV-40001", "PO-8812", "1600.00", qty="200", value="1300.00"), 3)
    assert pipeline._tolerance_left(seed.po_by_number("PO-8812"), opening_ledger() + [over]) == 0


def test_rush_fee_on_review_then_a_price_rise_is_held_end_to_end(client):  # noqa: F811
    # 50 bundles at the PO price plus the $240 expedite fee, approved on review; then 50 bundles
    # at $104.00 (+$200) on the same PO. Before, the second was approved: $440 over a $250 cap.
    first = run_pdf(client, "CS-8001.pdf", corwin_invoice_pdf("CS-8001", "100.00", qty="50", fee="240.00"))
    assert outcome(first) == ("needs_review", "charge_not_on_po")
    response = client.post(f"/api/runs/{first['id']}/review", json={"action": "approve", "note": "Fee agreed"})
    assert response.status_code == 200
    second = run_pdf(client, "CS-8002.pdf", corwin_invoice_pdf("CS-8002", "104.00", qty="50"))
    assert outcome(second) == ("needs_review", "price_over_tolerance")
    assert second["decision"]["headline"].endswith(
        "over the $250.00 tolerance ($240.00 already used on earlier invoices).")
    amounts = next(s for s in second["stages"] if s["key"] == "amounts")
    assert amounts["details"]["tolerance"]["allowed"] == "10.00"
    assert pipeline._tolerance_left(seed.po_by_number("PO-5107"), db.get_ledger()) == D("10.00")


# (10) the review guard measures a price rise like the rules

def guard(entry_changes):
    entry = {"vendor_id": "V-1001", "po_number": "PO-8812", "amount_payable": "4280.00", "tax_amount": "0.00",
             "price_drift": "300.00",
             "allocations": [{"line": 1, "qty": "400", "value": "2600.00"},
                             {"line": 2, "qty": "120", "value": "1680.00"}]}
    return pipeline._cannot_approve({"review": {"entry": {**entry, **entry_changes}}, "stages": []})


def test_review_guard_does_not_net_a_cheaper_line_against_a_dearer_one(client):  # noqa: F811
    # $300 of price rises on PO-8812 (tolerance $133.80), netted to $0 by a cheaper line.
    assert guard({}) == (
        "Can't approve: its prices are $300.00 above PO-8812 on the lines billed dearer, but only $133.80 of its "
        "price tolerance is left. A cheaper line doesn't make room for a dearer one. Ask the buyer to amend the "
        "PO first, or reject it and ask the vendor for a corrected invoice.")
    assert guard({"price_drift": "133.80"}) is None
    assert guard({"price_drift": "133.81"}) is None  # the rules' one-cent slack
    assert guard({"price_drift": "133.82"}).startswith("Can't approve: its prices are $133.82 above PO-8812")
    # Paying more than the lines' value is still worded as before.
    assert guard({"amount_payable": "4500.00", "price_drift": "0"}).startswith(
        "Can't approve: it would pay $4,500.00 against PO-8812, but the PO lines it bills come to $4,280.00")


# (2) and (3) the re-bill rule: waiting runs, and the same measure on both sides

def test_a_rebill_of_a_run_waiting_for_review_is_held():
    # CS-7731 waits for review (say it was dated before its PO); the same 100 bundles at $102.40
    # come back as CS-7731A on PO-5107. The saved entry's money is text, as the database returns it.
    cs_7731 = posted(CORWIN, "CS-7731", "PO-5112", "10240.00", qty="100", value="10000.00", drift="240.00")
    copy = single_line_invoice(BOX, "100", "102.40", "CS-7731A", "PO-5107", vendor_name="Corwin Supply Co.")
    result = duplicates(copy, CORWIN, seed.po_by_number("PO-5107"), opening_ledger(), [waiting_entry(6, cs_7731)])
    assert (result["result"], codes(result)) == ("hold", ["rebill_other_po"])
    assert result["findings"][0]["message"] == (
        "Possible re-bill: CS-7731 ($10,240.00, waiting for review in run #6) billed the same items for the same "
        "amount on PO-5112; this invoice quotes PO-5107.")
    rows = {row["field"]: row["other"] for row in result["details"]["compare"]}
    assert rows["Status"] == "Waiting for review in run #6" and rows["Amount"] == "$10,240.00"
    # A waiting run whose PO was only a guess, or one without an entry (nothing to post), isn't compared.
    assert codes(duplicates(copy, CORWIN, seed.po_by_number("PO-5107"), opening_ledger(),
                            [waiting_entry(6, cs_7731, inferred=True)])) == []
    no_entry = {**waiting_entry(6, cs_7731), "review": {"status": "open", "entry": None}}
    assert codes(duplicates(copy, CORWIN, seed.po_by_number("PO-5107"), opening_ledger(), [no_entry])) == []


def test_a_rebill_of_an_invoice_priced_below_the_po_is_held():
    # CS-8001 (100 bundles at $99.00) was posted on PO-5112: its allocation is booked at the PO
    # price ($10,000.00), so it paid $100.00 less than its PO lines. CS-8001B bills the same on PO-5107.
    cheaper = posted(CORWIN, "CS-8001", "PO-5112", "9900.00", qty="100", value="10000.00", run_id=5)
    copy = single_line_invoice(BOX, "100", "99.00", "CS-8001B", "PO-5107", vendor_name="Corwin Supply Co.")
    result = duplicates(copy, CORWIN, seed.po_by_number("PO-5107"), opening_ledger() + [cheaper])
    assert codes(result) == ["rebill_other_po"]
    assert result["findings"][0]["message"].startswith("Possible re-bill: CS-8001 ($9,900.00, approved in run #5)")


def test_a_rebill_counts_a_fee_whose_amount_comes_from_quantity_and_price():
    # CS-7702's bill (bundles + $240 fee), posted on PO-5107; the copy on PO-5112 prints no amount
    # on the fee line, only 1 x $240.00.
    cs_7702 = reviewed(posted(CORWIN, "CS-7702", "PO-5107", "10240.00", qty="100", value="10000.00"), 3)
    copy = invoice(vendor_name="Corwin Supply Co.", invoice_number="CS-7702B", po_number="PO-5112",
                   lines=[line(BOX, "100", "100.00", "10000.00"),
                          dict(line("Expedite fee - rush production and dispatch", "1", "240.00", "0"), amount=None)],
                   subtotal=D("10240.00"), tax_amount=D("0"), total=D("10240.00"), amount_due=D("10240.00"))
    result = duplicates(copy, CORWIN, seed.po_by_number("PO-5112"), opening_ledger() + [cs_7702])
    assert codes(result) == ["rebill_other_po"]
    assert "CS-7702 ($10,240.00, approved on review in run #3)" in result["findings"][0]["message"]


def test_a_rebill_while_the_first_waits_is_held_end_to_end(client):  # noqa: F811
    # CS-9001 on PO-5112 is dated October 29, the day before PO-5112 was raised, so it waits for
    # review; the same 100 bundles come back on PO-5107 as CS-9001A. Before, the copy was approved.
    first = run_pdf(client, "CS-9001.pdf", corwin_invoice_pdf("CS-9001", "102.40", po="PO-5112", date="10/29/2026"))
    assert outcome(first) == ("needs_review", "invoice_before_po")
    copy = run_pdf(client, "CS-9001A.pdf", corwin_invoice_pdf("CS-9001A", "102.40", po="PO-5107"))
    assert outcome(copy) == ("needs_review", "rebill_other_po")
    assert copy["decision"]["headline"] == (
        f"Possible re-bill: CS-9001 ($10,240.00, waiting for review in run #{first['id']}) billed the same items "
        "for the same amount on PO-5112; this invoice quotes PO-5107.")


# (9) approving a held run re-runs the duplicate checks

def test_approval_is_refused_when_a_rebill_was_posted_meanwhile(client):  # noqa: F811
    # CS-9001 waits (dated before PO-5107). CS-9002, the same bundles on PO-5112, is held as a
    # possible re-bill, and a reviewer approves it. Approving CS-9001 now would pay twice.
    first = run_pdf(client, "CS-9001.pdf", corwin_invoice_pdf("CS-9001", "102.40", po="PO-5107", date="10/20/2026"))
    assert outcome(first) == ("needs_review", "invoice_before_po")
    second = run_pdf(client, "CS-9002.pdf", corwin_invoice_pdf("CS-9002", "102.40", po="PO-5112",
                                                                  date="11/20/2026"))
    assert outcome(second) == ("needs_review", "rebill_other_po")
    assert client.post(f"/api/runs/{second['id']}/review",
                       json={"action": "approve", "note": "Both delivered"}).status_code == 200
    ledger_before = client.get("/api/data").json()["ledger"]
    response = client.post(f"/api/runs/{first['id']}/review", json={"action": "approve", "note": "Date typo"})
    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Can't approve: since this invoice was checked, the duplicate check finds something new. Possible "
        f"re-bill: CS-9002 ($10,240.00, approved on review in run #{second['id']}) billed the same items for the "
        "same amount on PO-5112; this invoice quotes PO-5107. Compare the two; if it's the same bill, reject this "
        "review and tell the vendor.")
    assert client.get("/api/data").json()["ledger"] == ledger_before
    assert client.post(f"/api/runs/{first['id']}/review",
                       json={"action": "reject", "note": "Same delivery"}).status_code == 200


def test_a_duplicate_finding_the_reviewer_already_saw_is_not_new():
    # QC-905 (no PO printed, PO-2207 guessed) was held with a note: same amount as QC-881. Approving
    # confirms the PO, so the re-check holds on QC-881, but with the words the reviewer already saw.
    inv = single_line_invoice("Shelf bracket, steel, 12 in", "200", "30.00", "QC-905", tax="495.00",
                              vendor_name="Quillon Components Inc.")
    po = seed.po_by_number("PO-2207")
    at_run_time = duplicates(inv, QUILLON, {**po, "inferred": True}, opening_ledger())
    run = {"review": {"entry": {"vendor_id": QUILLON["id"]}}, "extracted": as_text(inv), "epoch": 1,
           "stages": [{"key": "duplicates", "findings": at_run_time["findings"]}]}
    assert pipeline._new_duplicate(run, po, opening_ledger()) is None
    # The same check finds it as new when the run never saw it.
    fresh = {**run, "stages": [{"key": "duplicates", "findings": []}]}
    assert pipeline._new_duplicate(fresh, po, opening_ledger()).startswith("Same amount already billed on PO-2207: "
                                                                           "QC-881")
    # Nothing to compare without a vendor or a reading.
    assert pipeline._new_duplicate({**run, "extracted": None}, po, opening_ledger()) is None


def test_a_finding_against_a_run_that_has_since_been_posted_is_new():
    # The second Tilworth copy was held next to the first while it waited; the first has since been
    # approved, so approving the second now would pay the freight twice.
    tilworth_po = seed.po_by_number("PO-6035")
    inv = single_line_invoice(FREIGHT, "1", "2790.00", None, "PO-6035", vendor_name="Tilworth Logistics LLC")
    at_run_time = duplicates(inv, TILWORTH, tilworth_po, opening_ledger(),
                             [waiting(12, None, "PO-6035", "2790.00", vendor=TILWORTH)])
    first_posted = reviewed(posted(TILWORTH, None, "PO-6035", "2790.00"), 12)
    run = {"review": {"entry": {"vendor_id": TILWORTH["id"]}}, "extracted": as_text(inv), "epoch": 1,
           "stages": [{"key": "duplicates", "findings": at_run_time["findings"]}]}
    assert pipeline._new_duplicate(run, tilworth_po, opening_ledger() + [first_posted]) == (
        "Same amount already billed on PO-6035: an invoice without a number ($2,790.00, approved on review in run "
        "#12) asked for exactly this much.")


# (4) a row with no amount that adds nothing

def free_row_invoice(free_line, **changes):
    lines = invoice()["lines"][:2] + [free_line]  # brochures + posters = $4,280.00
    fields = dict(lines=lines, subtotal=D("4280.00"), tax_amount=D("353.10"), total=D("4633.10"),
                  amount_due=D("4633.10"))
    return invoice(**{**fields, **changes})


def test_a_no_charge_row_is_not_a_missing_amount():
    free = {"description": "Delivery to Austin stores - included at no charge", "quantity": None,
            "unit_price": None, "amount": None}
    qty_only = {"description": "Delivery to Austin stores", "quantity": D("1"), "unit_price": None, "amount": None}
    for row in (free, qty_only):
        inv = free_row_invoice(row)
        assert codes(checks.check_reading(inv, None)) == [], row
        result = checks.check_amounts(inv, VENDORS["V-1001"], seed.po_by_number("PO-8812"), opening_ledger())
        assert result["result"] in ("ok", "note"), codes(result)
    # No subtotal printed: the lines must make up what is asked for minus tax (plus any deposit).
    assert codes(checks.check_reading(free_row_invoice(free, subtotal=None), None)) == []


def test_a_missing_amount_that_matters_still_holds():
    free = {"description": "Delivery to Austin stores", "quantity": None, "unit_price": None, "amount": None}
    inv = free_row_invoice(free, subtotal=D("4460.00"), total=D("4813.10"), amount_due=D("4813.10"))
    assert codes(checks.check_reading(inv, None)) == ["read_incomplete"]
    assert checks.check_reading(inv, None)["findings"][0]["message"] == "The reader couldn't find the amount on line 3."
    # No subtotal: $4,280.00 of lines can't make up $4,813.10 - $353.10.
    assert codes(checks.check_reading(dict(inv, subtotal=None), None)) == ["read_incomplete"]


def test_lines_balance_follows_the_deposit_when_there_is_no_subtotal():
    final = dict(single_line_invoice(FITOUT, "1", "24000.00", "TV-2144", "PO-4418"), subtotal=None,
                 deposit_applied=D("7200.00"), total=D("24000.00"), amount_due=D("16800.00"))
    final["lines"].append({"description": "Site cleaning - no charge", "quantity": None, "unit_price": None,
                           "amount": None})
    assert checks._lines_balance(final)
    assert "read_incomplete" not in codes(checks.check_reading(final, None))
    assert not checks._lines_balance(dict(final, amount_due=D("17800.00"), total=D("25000.00")))


# (5) the amounts stage values a line like the verify stage

def test_amounts_stage_values_a_line_from_quantity_and_price():
    lines = invoice()["lines"]
    inv = invoice(lines=[dict(lines[0], amount=None), lines[1], lines[2]], subtotal=None)  # 400 x $6.50
    assert codes(checks.check_reading(inv, None)) == ["subtotal_from_lines"]
    result = checks.check_amounts(inv, VENDORS["V-1001"], seed.po_by_number("PO-8812"), opening_ledger())
    assert "tax_over_rate" not in codes(result)
    assert [f["message"] for f in result["findings"] if f["code"] == "sales_tax"] == [
        "Sales tax $367.95 billed separately (8.25% of $4,460.00); PO amounts are net of tax."]
    rush = dict(line(RUSH, "1", "50.00", "0"), amount=None)
    result = checks.check_amounts(invoice(lines=lines + [rush]), VENDORS["V-1001"], seed.po_by_number("PO-8812"),
                                  opening_ledger())
    assert [f["message"] for f in result["findings"] if f["code"] == "charge_not_on_po"] == [
        "Rush fee - weekend print run ($50.00) isn't on PO-8812. Tolerance covers small price changes, not "
        "charges nobody ordered."]


# (6) and (7) the duplicate headlines in the table's words

def test_same_amount_headline_says_billed_only_for_a_posted_invoice():
    inv = single_line_invoice(FREIGHT, "1", "2790.00", None, "PO-6035", vendor_name="Tilworth Logistics LLC")
    earlier = posted(TILWORTH, None, "PO-6035", "2790.00", run_id=12)
    result = duplicates(inv, TILWORTH, seed.po_by_number("PO-6035"), [earlier])
    assert result["findings"][0]["message"].startswith("Same amount already billed on PO-6035: an invoice without "
                                                       "a number ($2,790.00, approved in run #12)")


def test_already_processed_uses_the_status_words():
    inv = invoice(invoice_number="INV-30418")
    po = seed.po_by_number("PO-8812")
    for row, text in ((posted(VENDORS["V-1001"], "INV-30418", "PO-8812", "4827.95", run_id=1),
                       "Already processed: INV-30418 was approved in run #1."),
                      (reviewed(posted(VENDORS["V-1001"], "INV-30418", "PO-8812", "4827.95"), 3),
                       "Already processed: INV-30418 was approved on review in run #3.")):
        result = duplicates(inv, VENDORS["V-1001"], po, [row])
        rows = {r["field"]: r["other"] for r in result["details"]["compare"]}
        assert result["findings"][0]["message"] == text
        assert text.endswith(rows["Status"][0].lower() + rows["Status"][1:] + ".")


def test_the_demo_rerun_still_reads_approved_in_run_1(client):  # noqa: F811
    assert outcome(run_sample(client, "ashlow-30418")) == ("approved", None)
    again = run_sample(client, "ashlow-30418")
    assert outcome(again) == ("rejected", "duplicate_exact")
    assert again["decision"]["headline"] == "Already processed: INV-30418 was approved in run #1."


# (8) only real dates are compared

def test_impossible_dates_are_not_compared():
    for text in ("2026-02-30", "2026-13-01", "2026-00-10", "2026-04-31", "20261112", "2026-W46-4"):
        assert checks._iso_day(text) is None, text
    for text in ("2026-02-28", "2028-02-29", "2026-11-12"):
        assert checks._iso_day(text) == text
    early_but_impossible = invoice(invoice_number="CS-7799", po_number="PO-5107", invoice_date="2026-02-30")
    assert codes(checks.find_po(early_but_impossible, CORWIN, opening_ledger())[0]) == []
    early = invoice(invoice_number="CS-7799", po_number="PO-5107", invoice_date="2026-02-28")
    assert codes(checks.find_po(early, CORWIN, opening_ledger())[0]) == ["invoice_before_po"]
