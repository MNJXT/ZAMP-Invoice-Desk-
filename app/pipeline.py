"""Runs one invoice through the eight stages, in a background worker thread.

Every stage is marked "running" when it starts and saved again when it ends,
so the run page (polling GET /api/runs/{id}) watches the stages happen live.
The AI is used only in the read stage; checks.py makes every decision.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from app import checks, db, pdfinfo, reader, seed
from app.config import settings

log = logging.getLogger("invoice_desk.pipeline")

# At most two invoices are processed at the same time; more wait their turn (their
# stages show as waiting). This keeps a burst of uploads from exhausting the memory
# of a small server. A waiting run doesn't hold its PDF in memory: the worker loads
# it from the database when the run starts.
WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="run")

STAGES = [
    ("receive", "Receive file"),
    ("read", "Read invoice (AI)"),
    ("verify", "Check the reading"),
    ("vendor", "Match vendor"),
    ("po", "Find purchase order"),
    ("duplicates", "Duplicate check"),
    ("amounts", "Compare with PO"),
    ("decision", "Decide & record"),
]

DECISION_TO_RESULT = {"approved": "ok", "needs_review": "hold", "rejected": "reject"}


def submit(file_name: str, content: bytes, source: str, sample_id: str | None = None) -> int:
    """Store the file, create the run and start processing it. Returns the run id."""
    sha256 = hashlib.sha256(content).hexdigest()
    db.save_file(sha256, file_name, content)
    kind = reader_kind()
    run_id = db.create_run(file_name=file_name, file_sha256=sha256, source=source,
                           sample_id=sample_id, reader=kind, stages=_new_stages(kind))
    WORKERS.submit(process, run_id, sha256)
    return run_id


def _new_stages(kind: str) -> list[dict]:
    stages = []
    for key, title in STAGES:
        if key == "read" and kind != "ai":
            title = "Read invoice (text parser)"
        stages.append({"key": key, "title": title, "status": "pending", "result": None,
                       "summary": None, "started_at": None, "finished_at": None,
                       "duration_ms": None, "details": {}, "findings": []})
    return stages


class Progress:
    """The run's stage list. Saved to the database after every change."""

    def __init__(self, run_id: int, stages: list[dict]):
        self.run_id = run_id
        self.stages = {stage["key"]: stage for stage in stages}
        self.results = {}  # key -> StageResult of the stages that ran (input to checks.decide)
        self._clock = {}

    def _save(self):
        db.update_run(self.run_id, stages=list(self.stages.values()))

    def start(self, key: str) -> None:
        self.stages[key].update(status="running", started_at=db.now_iso())
        self._save()
        self._clock[key] = time.perf_counter()  # times the stage's own work, not the save

    def finish(self, key: str, result: dict) -> dict:
        elapsed_ms = round((time.perf_counter() - self._clock[key]) * 1000)
        self.stages[key].update(
            status="skipped" if result["result"] == "skipped" else "done",
            result=result["result"], summary=result["summary"],
            details=result.get("details") or {}, findings=result.get("findings") or [],
            finished_at=db.now_iso(), duration_ms=elapsed_ms)
        self.results[key] = result
        self._save()
        return result

    def skip(self, key: str, reason: str) -> None:
        self.stages[key].update(status="skipped", result="skipped", summary=reason)
        self._save()

    def can_run(self, key: str, have_invoice: bool = True) -> bool:
        """False (and the stage is marked skipped) after a reject, or when nothing was read."""
        if any(r["result"] == "reject" for r in self.results.values()):
            self.skip(key, "Skipped: an earlier stage already rejected this document.")
            return False
        if not have_invoice:
            self.skip(key, "Skipped: nothing was read from the file.")
            return False
        return True

    def fail(self, error: str) -> None:
        """Unexpected error: the running stage failed and the rest will not run."""
        for stage in self.stages.values():
            if stage["status"] == "running":
                stage.update(status="failed", summary=f"Unexpected error: {error}", finished_at=db.now_iso())
            elif stage["status"] == "pending":
                stage.update(status="skipped", result="skipped", summary="Not run: the run stopped with an error.")
        self._save()


def process(run_id: int, sha256: str) -> None:
    """Worker body: run the stages, then save the outcome (or the error)."""
    run = db.get_run(run_id)
    progress = Progress(run_id, run["stages"])
    started = time.perf_counter()
    try:
        _run_stages(run_id, db.get_file(sha256), sha256, progress)
        status, error = "done", None
    except Exception as exc:  # anything unexpected must still end the run cleanly
        log.exception("run %s failed", run_id)
        # Only the error's type is shown: its text can contain SQL or file contents.
        # The full details are in the server log.
        progress.fail(type(exc).__name__)
        status, error = "error", f"Unexpected error ({type(exc).__name__}). The details are in the server log."
    db.update_run(run_id, status=status, error=error, finished_at=db.now_iso(),
                  duration_ms=round((time.perf_counter() - started) * 1000))


def _run_stages(run_id: int, content: bytes, sha256: str, p: Progress) -> None:
    inv = vendor = po = None

    # 1. Receive: is it a PDF we can open, with a sane number of pages?
    p.start("receive")
    info = pdfinfo.inspect(content)
    p.finish("receive", _receive_result(info))

    # 2. Read: the only AI step. It turns the PDF into fields; it decides nothing.
    if p.can_run("read"):
        p.start("read")
        result, inv, meta = _read(content, info)
        p.finish("read", result)
        if inv is not None:
            db.update_run(run_id, extracted=inv, reader=meta.get("reader"))

    # 3-4. Rules only from here on. (A check whose input is missing, e.g. no
    # vendor or no PO, returns a "skipped" result itself.)
    if p.can_run("verify", inv is not None):
        p.start("verify")
        p.finish("verify", checks.check_reading(inv, info))
    if p.can_run("vendor", inv is not None):
        p.start("vendor")
        result, vendor = checks.match_vendor(inv)
        p.finish("vendor", result)

    # 5-8 read the ledger (PO balances, earlier invoices) and may post to it, so they
    # run under the global lock: two runs can't both spend the same PO balance, and a
    # reset can't land halfway through.
    with db.LEDGER_LOCK:
        epoch = db.get_state()["epoch"]
        ledger_rows = db.get_ledger()
        db.update_run(run_id, epoch=epoch)  # checked against this epoch's ledger

        if p.can_run("po", inv is not None):
            p.start("po")
            result, po = checks.find_po(inv, vendor, ledger_rows)
            p.finish("po", result)
        if p.can_run("duplicates", inv is not None):
            p.start("duplicates")
            p.finish("duplicates", checks.check_duplicates(
                inv, vendor, po, ledger_rows, db.runs_with_open_review(), epoch,
                db.runs_with_file(sha256, exclude_id=run_id)))
        if p.can_run("amounts", inv is not None):
            p.start("amounts")
            p.finish("amounts", checks.check_amounts(inv, vendor, po, ledger_rows))

        p.start("decision")
        decision = checks.decide(p.results, inv, vendor, po)
        entry = _ledger_entry(inv, vendor, po, decision, p.results.get("amounts"))
        post = decision["status"] == "approved" and entry is not None
        decision["posted"] = post
        # A held invoice keeps its ledger entry, so a human approval posts exactly what
        # the rules computed.
        review = ({"status": "open", "opened_at": db.now_iso(), "entry": entry}
                  if decision["status"] == "needs_review" else None)
        # One transaction: an approved run and its ledger row are saved together or not at all.
        ledger_id = db.save_outcome(
            run_id, {"decision": decision, "decision_status": decision["status"], "review": review,
                     "vendor": decision.get("vendor"), "invoice_number": decision.get("invoice_number"),
                     "po_number": decision.get("po_number"), "amount": decision.get("amount")},
            entry={**entry, "note": decision["headline"]} if post else None, source="run")
        p.finish("decision", {"result": DECISION_TO_RESULT[decision["status"]],
                              "summary": decision["headline"],
                              "details": {"ledger_id": ledger_id},
                              "findings": []})


# ---- stage helpers -------------------------------------------------------------

def _receive_result(info: dict) -> dict:
    """Stage 1 result from pdfinfo.inspect(): a PDF we can't use is rejected here."""
    # Not the text layer itself: it would be resent on every poll of the run page.
    details = {key: info[key] for key in ("sha256", "size", "pages", "page_kinds")}
    if info["error"]:
        found = checks.finding("unreadable_file", "reject", info["error"], checks.AP_CLERK,
                               "Ask the vendor to send the invoice again as a normal PDF.")
        return checks.stage_result([found], info["error"], details)
    pages = info["pages"]
    scanned = info["page_kinds"].count("scan")
    if scanned == 0:
        layer = "text layer on every page"
    elif scanned == pages:
        layer = "scanned image, no text layer"
    else:
        layer = f"{scanned} of {pages} pages scanned"
    return checks.stage_result([], f"PDF opened: {pages} page{'s' if pages != 1 else ''}, {layer}.", details)


# AI reads in the last hour (monotonic timestamps), for the AI_READS_PER_HOUR limit.
# In memory on purpose: it only has to protect the API key of this one process.
_ai_reads: deque[float] = deque()
_ai_reads_lock = threading.Lock()


def _take_ai_read() -> bool:
    """Count one AI read; False if the hourly limit is already used up."""
    now = time.monotonic()
    with _ai_reads_lock:
        while _ai_reads and now - _ai_reads[0] >= 3600:
            _ai_reads.popleft()
        if len(_ai_reads) >= settings.ai_reads_per_hour:
            return False
        _ai_reads.append(now)
        return True


def reader_kind() -> str:
    """'ai' or 'text': which reader new runs will use."""
    return reader.get_reader().mode


def _read(content: bytes, info: dict):
    """Stage 2. Returns (StageResult, invoice or None, reader meta or None)."""
    def failed(message: str):
        found = checks.finding("read_failed", "hold", message, checks.AP_CLERK,
                               "Run the invoice again later, or key it in by hand.")
        return checks.stage_result([found], message), None, None

    the_reader = reader.get_reader()
    if the_reader.mode == "ai" and not _take_ai_read():
        return failed("AI reader hourly limit reached")
    try:
        inv, meta = the_reader.read(content, info)
    except reader.ReaderError as exc:
        return failed(str(exc))

    filled = sum(1 for key, value in inv.items()
                 if key not in ("lines", "unreadable_fields", "reader_notes") and value is not None)
    lines = len(inv.get("lines") or [])
    summary = f"{meta['label']} read {filled} fields and {lines} line item{'s' if lines != 1 else ''}."
    # Our own words only: the reader's note may be model-written, so it is shown on its
    # own, labelled, in the stage details and never copied into a summary or headline.
    if meta["reader"] == "text" and not pdfinfo.has_text_layer(info):
        summary += " It can only read a text layer, and this file is a scanned image."
    elif inv.get("reader_notes"):
        summary += " The reader left a note for a person (see the details)."
    # meta = reader, label, model, duration_ms, usage, and the raw answer (kept for audit).
    return {"result": "note" if inv.get("reader_notes") else "ok", "summary": summary,
            "details": {"invoice": inv, **meta}, "findings": []}, inv, meta


def _ledger_entry(inv, vendor, po, decision, amounts_result) -> dict | None:
    """What approving this invoice would add to the ledger; None (nothing can be posted)
    if the vendor, the PO or the amount to pay is unknown."""
    posting = ((amounts_result or {}).get("details") or {}).get("proposed_posting")
    if not (inv and vendor and po and posting) or decision["amount"] is None:
        return None
    return {"vendor_id": vendor["id"], "invoice_number": inv.get("invoice_number"),
            "po_number": po["number"], "invoice_date": inv.get("invoice_date"),
            "service_month": inv.get("service_month"), "kind": "invoice",
            "amount_payable": decision["amount"], "tax_amount": inv.get("tax_amount"),
            "price_drift": posting["price_drift"], "allocations": posting["allocations"]}


# ---- human review ----------------------------------------------------------------

def review_actions(run: dict, epoch: int) -> list[str]:
    """Buttons the UI may show: only for an open review from the current epoch.
    Approve also needs a ledger entry to post, i.e. a known vendor, PO and amount."""
    review = run.get("review") or {}
    if run.get("decision_status") != "needs_review" or review.get("status") != "open" or run.get("epoch") != epoch:
        return []
    return ["approve", "reject"] if review.get("entry") else ["reject"]


class ReviewError(Exception):
    """A review request that isn't allowed; the message is shown to the user."""


def _paid_against_po(entry: dict) -> tuple[Decimal, Decimal]:
    """(what approving this entry pays against its PO, what its PO lines are worth at PO prices).
    Paid against the PO = amount payable minus tax: PO amounts are net of tax, and a deposit
    the invoice deducts is already out of the amount payable (and out of the allocations)."""
    paid = checks.dec(entry["amount_payable"]) - (checks.dec(entry.get("tax_amount")) or checks.ZERO)
    value = sum((checks.dec(a["value"]) for a in entry["allocations"]), checks.ZERO)
    return paid, value


def _tolerance_left(po: dict, ledger_rows) -> Decimal:
    """The PO's price tolerance not yet used by earlier postings (never below zero), exactly as
    the rules count it (checks._tolerance): price drift already posted and any extra charge a
    reviewer accepted come out of the same once-per-PO allowance, so repeated approvals can't
    each take another $250."""
    allowed = checks._tolerance([], po, ledger_rows, seed.po_total(po))[0]["allowed"]
    return max(allowed, checks.ZERO)


def _pays_more_than_po(po: dict, entry: dict, ledger_rows) -> str | None:
    """Why approving would pay more than the PO lines it bills plus the price tolerance still
    left on the PO, or None. A reviewer may accept a price rise or a charge the buyer agreed,
    but only inside the tolerance: whatever is paid above the PO lines' value comes out of the
    same once-per-PO allowance the rules use, so $60,000 can't be paid on a $10,000 PO. The
    price rise is also measured as the rules measure it (dearer lines only, the drift the
    approval books): a cheaper line doesn't make room for a dearer one here either."""
    paid, value = _paid_against_po(entry)
    drift = checks.dec(entry.get("price_drift")) or checks.ZERO
    room = _tolerance_left(po, ledger_rows)
    if max(paid - value, drift) <= room + checks.CENT:
        return None
    tolerance = (f"only {checks.money(room)} of its price tolerance is left" if room > 0
                 else "none of its price tolerance is left")
    fix = "Ask the buyer to amend the PO first, or reject it and ask the vendor for a corrected invoice."
    if paid - value <= room + checks.CENT:  # net it fits; the dearer lines alone don't
        return (f"Can't approve: its prices are {checks.money(drift)} above {po['number']} on the lines billed "
                f"dearer, but {tolerance}. A cheaper line doesn't make room for a dearer one. {fix}")
    tax = checks.dec(entry.get("tax_amount")) or checks.ZERO
    before_tax = " before tax" if tax > 0 else ""
    return (f"Can't approve: it would pay {checks.money(paid)}{before_tax} against {po['number']}, but the "
            f"PO lines it bills come to {checks.money(value)} and {tolerance}, so at most "
            f"{checks.money(value + room)} can be approved. {fix}")


def _drift_to_book(entry: dict) -> Decimal:
    """The price drift an approval on review posts: the drift the rules measured. An accepted
    charge that isn't a price rise (CS-7702's rush fee) is not booked as drift: it stays visible as
    paid above the PO lines' value, and checks.extras_posted counts it against the tolerance."""
    return checks.dec(entry.get("price_drift")) or checks.ZERO


def _stage(run: dict, key: str) -> dict:
    return next((s for s in run.get("stages") or [] if s["key"] == key), None) or {}


def _new_duplicate(run: dict, po: dict, ledger_rows) -> str | None:
    """A duplicate or re-bill that the duplicate check finds now, against the ledger as it is
    now, but didn't find when the rules ran (say the same delivery was re-sent on another PO
    and approved while this run waited), or None. Approving confirms the PO, so a guessed PO
    is checked as if it were printed. A finding the reviewer already saw, with the same
    words, isn't new; one whose earlier invoice has since been posted is."""
    entry = run["review"]["entry"]
    vendor = seed.vendor_by_id(entry.get("vendor_id"))
    if vendor is None or not run.get("extracted"):
        return None
    seen = [(f["code"], f["message"]) for f in _stage(run, "duplicates").get("findings") or []]
    now = checks.check_duplicates(run["extracted"], vendor, {**po, "inferred": False}, ledger_rows, [],
                                  run.get("epoch"), [])
    for found in sorted(now["findings"], key=checks._priority):
        if found["severity"] in ("hold", "reject") and not any(
                code == found["code"] and message.startswith(found["message"]) for code, message in seen):
            return found["message"]
    return None


def _cannot_approve(run: dict) -> str | None:
    """Why approving now would be unsafe, or None. Four checks against the ledger as it is now:
    1. The saved entry was worked out against the PO as it was when the rules ran. If
       anything has been posted to that PO since (say the corrected invoice was approved),
       every check is out of date: the invoice has to be run again.
    2. The duplicate and re-bill checks run again: an invoice posted on another PO while this
       one waited may bill the same delivery.
    3. A person may accept a price or a charge, but not bill more than the PO allows.
    4. Nor pay more than its PO lines are worth plus the price tolerance still left on the PO."""
    entry = run["review"]["entry"]
    po = seed.po_by_number(entry["po_number"])
    ledger_rows = db.get_ledger()
    checked = (_stage(run, "amounts").get("details") or {}).get("remaining_before")
    left = checks.po_balance(po, ledger_rows)["remaining_value"]
    if checked is not None and not checks.same_money(left, checked):
        return (f"{po['number']} has changed since this invoice was checked: {checks.money(left)} is left now, "
                f"not {checks.money(checked)}. Reject this review, then run the invoice again to check it "
                "against the PO as it is now.")
    duplicate = _new_duplicate(run, po, ledger_rows)
    if duplicate:
        return (f"Can't approve: since this invoice was checked, the duplicate check finds something new. "
                f"{duplicate} Compare the two; if it's the same bill, reject this review and tell the vendor.")
    problem = checks.posting_problem(po, entry["allocations"], ledger_rows)
    if problem:
        return (f"Can't approve: {problem}. Ask the buyer to amend the PO first, or reject it and ask "
                "the vendor for a corrected invoice.")
    return _pays_more_than_po(po, entry, ledger_rows)


def apply_review(run_id: int, action: str, note: str, reviewer: str) -> None:
    """A person approves or rejects a run that needs review. Approve posts to the ledger."""
    note, reviewer = (note or "").strip(), (reviewer or "").strip() or "Reviewer"
    if not note:
        raise ReviewError("Add a note: every manual decision needs a reason on record.")
    with db.LEDGER_LOCK:
        run = db.get_run(run_id)
        allowed = review_actions(run, db.get_state()["epoch"])
        if action not in allowed:
            if allowed:  # open review, but only "reject" is possible
                raise ReviewError("Can't approve: the vendor, purchase order or amount is unknown, "
                                  "so there is nothing to post. Reject it instead.")
            raise ReviewError("This run has no open review (already decided, or closed by a demo reset).")
        if action == "approve" and (problem := _cannot_approve(run)):
            raise ReviewError(problem)
        review = {**run["review"], "status": "approved" if action == "approve" else "rejected",
                  "note": note, "reviewer": reviewer, "decided_at": db.now_iso()}
        entry = ({**review["entry"], "price_drift": _drift_to_book(review["entry"]),
                  "note": f"Approved by {reviewer}: {note}"} if action == "approve" else None)
        # One transaction: the review and its ledger row (for an approval) are saved together.
        db.save_outcome(run_id, {"review": review}, entry=entry, source="review")
