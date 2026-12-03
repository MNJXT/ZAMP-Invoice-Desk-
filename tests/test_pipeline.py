"""End-to-end tests through the HTTP API.

Each test gets a fresh temporary SQLite database and uses the text reader, so
no AI key is needed. The scanned sample has no text layer, so for that one file
the reader is replaced by a stub that returns what the scan says (built from
sample_data), standing in for the AI reader.
"""
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main, reader
from app.config import settings
from app.sample_data import DEMO_SEQUENCE, SAMPLES, sample_by_id

ROOT = Path(__file__).resolve().parent.parent
SCAN = sample_by_id("merrow-1179")


@pytest.fixture(scope="session", autouse=True)
def sample_pdfs():
    """Build samples/ with tools/make_samples.py if it hasn't been run yet."""
    if not all((ROOT / "samples" / s["file"]).is_file() for s in SAMPLES):
        subprocess.run([sys.executable, "tools/make_samples.py"], cwd=ROOT, check=True)


def scan_invoice() -> dict:
    """What a perfect reader returns for the scanned Merrow invoice: the printed values,
    normalised the same way the real readers do it (dates, service month, money)."""
    meta, totals = dict(SCAN["meta"]), dict(SCAN["totals"])
    return reader.normalize_invoice({
        "document_type": "invoice",
        "vendor_name": SCAN["vendor"]["name"],
        "invoice_number": meta["Invoice No"],
        "invoice_date": meta["Invoice Date"],
        "po_number": meta["PO No"],
        "service_period_text": meta["Service Period"],
        "lines": [{"description": d, "quantity": q, "unit_price": p, "amount": a}
                  for d, q, p, a in SCAN["lines"]],
        "subtotal": totals["Subtotal"],
        "tax_amount": totals["Tax"],
        "total": totals["Total Due"],
        "amount_due": totals["Total Due"],
    })


class ScanStubReader:
    """Answers for the scanned sample; every other file goes to the real text reader."""
    mode, label = "text", "Text parser + scan stub"

    def __init__(self, text_reader):
        self.text_reader = text_reader
        self.scan_bytes = (ROOT / "samples" / SCAN["file"]).read_bytes()

    def read(self, pdf_bytes, pdf_info):
        if pdf_bytes == self.scan_bytes:
            return scan_invoice(), {"reader": "text", "label": self.label, "model": None,
                                    "duration_ms": 0, "usage": None, "raw": None}
        return self.text_reader.read(pdf_bytes, pdf_info)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setattr(settings, "reader", "text")
    stub = ScanStubReader(reader.TextReader())
    monkeypatch.setattr(reader, "get_reader", lambda: stub)
    with TestClient(main.app) as test_client:  # runs startup: tables + opening ledger
        yield test_client


def wait_for(client, run_id: int) -> dict:
    """Poll the run like the UI does until its background thread has finished."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


def run_sample(client, sample_id: str) -> dict:
    response = client.post(f"/api/runs/sample/{sample_id}")
    assert response.status_code == 202
    return wait_for(client, response.json()["id"])


def outcome(run: dict) -> tuple:
    return run["decision"]["status"], run["decision"]["code"]


def test_demo_sequence(client):
    for sample_id, status, code in DEMO_SEQUENCE:
        run = run_sample(client, sample_id)
        assert run["status"] == "done", run["error"]
        assert outcome(run) == (status, code), f"{sample_id}: {run['decision']['headline']}"
        assert all(stage["status"] in ("done", "skipped") for stage in run["stages"])
        payable = sample_by_id(sample_id)["expected"]["payable"]
        if payable is not None:
            assert run["decision"]["amount"] == str(payable)

    stats = client.get("/api/stats").json()
    assert (stats["total"], stats["approved"], stats["needs_review"], stats["rejected"]) == (12, 4, 6, 2)
    assert stats["open_reviews"] == 6 and stats["errors"] == 0
    # INV-30418 + CS-7731 + TV-2144 + MF-1187
    assert stats["approved_amount"] == "36367.95"


def test_review_steps_after_the_demo_sequence(client):
    # The demo's review steps, after the whole sequence: approving a held run re-runs the
    # duplicate checks against the ledger, and none of these finds anything new.
    runs = {}
    for sample_id, status, code in DEMO_SEQUENCE:
        runs[sample_id] = run_sample(client, sample_id)
    assert runs["ashlow-30418"]["decision"]["headline"] == "Already processed: INV-30418 was approved in run #1."

    def review(sample_id, action, note="OK"):
        return client.post(f"/api/runs/{runs[sample_id]['id']}/review", json={"action": action, "note": note})

    assert review("corwin-7702", "approve").status_code == 200
    refused = review("tarnvale-2139", "approve")
    assert refused.status_code == 400 and refused.json()["detail"].startswith(
        "PO-4418 has changed since this invoice was checked: $0.00 is left now, not $16,800.00.")
    assert review("tarnvale-2139", "reject").status_code == 200
    assert runs["halberd-2210"]["review_actions"] == ["reject"]
    assert review("halberd-2210", "approve").status_code == 400
    assert review("halberd-2210", "reject").status_code == 200
    # The other held runs: QC-905 (PO confirmed by the buyer) and Tilworth can be approved; the
    # scan's November is stale once MF-1187 posted on PO-3301.
    assert review("quillon-905", "approve").status_code == 200
    assert review("tilworth-nov", "approve").status_code == 200
    assert review("merrow-1179", "approve").json()["detail"].startswith("PO-3301 has changed")


def test_reset_restores_ledger_and_allows_rerun(client):
    opening = client.get("/api/data").json()["ledger"]
    assert outcome(run_sample(client, "ashlow-30418")) == ("approved", None)
    ledger = client.get("/api/data").json()["ledger"]
    assert len(ledger) == len(opening) + 1
    assert ledger[-1]["invoice_number"] == "INV-30418" and ledger[-1]["source"] == "run"

    response = client.post("/api/reset")
    assert response.json() == {"ok": True, "epoch": 2}
    data = client.get("/api/data").json()
    strip = lambda rows: [{k: v for k, v in r.items() if k not in ("id", "posted_at")} for r in rows]
    assert strip(data["ledger"]) == strip(opening)
    assert data["epoch"] == 2 and data["last_reset_at"]

    # The same invoice is no longer a duplicate after the reset.
    assert outcome(run_sample(client, "ashlow-30418")) == ("approved", None)


def test_duplicate_pending_is_cleared_by_reset(client):
    first = run_sample(client, "corwin-7702")
    assert outcome(first) == ("needs_review", "charge_not_on_po")
    assert first["review"]["status"] == "open"
    assert outcome(run_sample(client, "corwin-7702")) == ("rejected", "duplicate_pending")

    client.post("/api/reset")
    first = client.get(f"/api/runs/{first['id']}").json()
    assert first["review"]["status"] == "closed_by_reset" and first["review_actions"] == []
    assert outcome(run_sample(client, "corwin-7702")) == ("needs_review", "charge_not_on_po")


def test_review_approve_posts_to_ledger(client):
    run = run_sample(client, "corwin-7702")
    assert run["review_actions"] == ["approve", "reject"]
    url = f"/api/runs/{run['id']}/review"
    assert client.post(url, json={"action": "approve", "note": ""}).status_code == 400  # note required

    response = client.post(url, json={"action": "approve", "note": "Rush fee agreed by Sam Okafor",
                                      "reviewer": "Test reviewer"})
    assert response.status_code == 200
    body = response.json()
    assert body["review"]["status"] == "approved" and body["review_actions"] == []

    row = client.get("/api/data").json()["ledger"][-1]
    assert (row["source"], row["run_id"], row["invoice_number"]) == ("review", run["id"], "CS-7702")
    # The accepted $240 fee is not a price rise, so it isn't booked as price drift ...
    assert (row["amount_payable"], row["tax_amount"], row["price_drift"]) == ("10240.00", "0.00", "0.00")
    # ... but it still comes out of PO-5107's once-per-PO tolerance ($250 - $240 = $10 left),
    # so a second unordered charge on this PO can't take another $250 on review.
    from app import db, pipeline, seed
    assert pipeline._tolerance_left(seed.po_by_number("PO-5107"), db.get_ledger()) == Decimal("10.00")
    assert client.post(url, json={"action": "approve", "note": "again"}).status_code == 400
    # Cleared for payment now, so the dashboard's approved amount includes it.
    assert client.get("/api/stats").json()["approved_amount"] == "10240.00"

    # The posting now counts: the same invoice is an exact duplicate.
    assert outcome(run_sample(client, "corwin-7702")) == ("rejected", "duplicate_exact")


def test_review_approval_is_refused_once_the_po_has_changed(client):
    # The canonical demo order: TV-2139 is held, then the corrected TV-2144 is approved.
    held = run_sample(client, "tarnvale-2139")
    assert outcome(held) == ("needs_review", "over_balance") and held["review_actions"] == ["approve", "reject"]
    assert outcome(run_sample(client, "tarnvale-2144")) == ("approved", None)

    # Approving TV-2139 now would bill PO-4418 twice, so it is refused with the reason.
    url = f"/api/runs/{held['id']}/review"
    ledger_before = client.get("/api/data").json()["ledger"]
    response = client.post(url, json={"action": "approve", "note": "Looks fine"})
    assert response.status_code == 400
    assert response.json()["detail"].startswith(
        "PO-4418 has changed since this invoice was checked: $0.00 is left now, not $16,800.00.")
    assert client.get("/api/data").json()["ledger"] == ledger_before
    assert client.post(url, json={"action": "reject", "note": "Replaced by TV-2144"}).status_code == 200


def test_review_approval_cannot_bill_more_than_the_po(client):
    # TV-2139 forgets the deposit: approving it would bill PO-4418 for $24,000.00 with $16,800.00 left.
    held = run_sample(client, "tarnvale-2139")
    response = client.post(f"/api/runs/{held['id']}/review", json={"action": "approve", "note": "Pay it"})
    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Can't approve: it would bill $24,000.00 against PO-4418, but only $16,800.00 is left. "
        "Ask the buyer to amend the PO first, or reject it and ask the vendor for a corrected invoice.")
    assert client.get(f"/api/runs/{held['id']}").json()["review"]["status"] == "open"


def corwin_invoice_pdf(number: str, unit_price: str, qty: str = "100", fee: str | None = None,
                       po: str = "PO-5107", date: str = "11/18/2026") -> bytes:
    """CS-7702's layout, re-rendered as `qty` bundles at another unit price, on another PO and
    date, with an expedite fee only when `fee` is given."""
    import importlib.util
    from decimal import Decimal as D
    spec = importlib.util.spec_from_file_location("make_samples", ROOT / "tools" / "make_samples.py")
    make_samples = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make_samples)
    sample = dict(sample_by_id("corwin-7702"))
    box, count = sample["lines"][0][0], D(qty)
    lines = [(box, count, D(unit_price), count * D(unit_price))]
    if fee is not None:
        lines.append(("Expedite fee - rush production and dispatch", D("1"), D(fee), D(fee)))
    total = sum(amount for *_, amount in lines)
    changed = {"Invoice #": number, "Customer PO": po, "Date": date}
    sample["meta"] = [(k, changed.get(k, v)) for k, v in sample["meta"]]
    sample["lines"] = lines
    sample["totals"] = [("Subtotal", total), ("Sales Tax", D("0.00")), ("Total Due", total)]
    return make_samples.render(sample)


def run_pdf(client, name: str, pdf: bytes) -> dict:
    """Upload a PDF and wait for its run to finish."""
    response = client.post("/api/runs", files={"file": (name, pdf, "application/pdf")})
    assert response.status_code == 202
    return wait_for(client, response.json()["id"])


def test_review_approval_cannot_pay_far_beyond_the_po(client):
    # 100 bundles at $600 on the $10,000 PO-5107: the PO lines are worth $10,000, the invoice asks $60,000.
    pdf = corwin_invoice_pdf("CS-7790", "600.00")
    response = client.post("/api/runs", files={"file": ("CS-7790.pdf", pdf, "application/pdf")})
    held = wait_for(client, response.json()["id"])
    assert outcome(held) == ("needs_review", "price_over_tolerance")
    assert held["review_actions"] == ["approve", "reject"]

    ledger_before = client.get("/api/data").json()["ledger"]
    response = client.post(f"/api/runs/{held['id']}/review", json={"action": "approve", "note": "Pay it"})
    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Can't approve: it would pay $60,000.00 against PO-5107, but the PO lines it bills come to "
        "$10,000.00 and only $250.00 of its price tolerance is left, so at most $10,250.00 can be approved. "
        "Ask the buyer to amend the PO first, or reject it and ask the vendor for a corrected invoice.")
    assert client.get("/api/data").json()["ledger"] == ledger_before
    assert client.get(f"/api/runs/{held['id']}").json()["review"]["status"] == "open"


def test_review_approval_overspend_boundary(client):
    # What a review may pay on PO-5107: its PO lines' value plus the tolerance still left
    # (the lower of 3% of $10,000 and $250), with the rules' one-cent slack.
    from app import pipeline

    def refusal(payable, tax="0.00", allocations=None):
        allocations = [{"line": 1, "qty": "100", "value": "10000.00"}] if allocations is None else allocations
        entry = {"po_number": "PO-5107", "amount_payable": payable, "tax_amount": tax,
                 "price_drift": "0", "allocations": allocations}
        return pipeline._cannot_approve({"review": {"entry": entry}, "stages": []})

    assert refusal("10250.00") is None
    assert refusal("10250.01") is None
    assert refusal("10250.02") == (
        "Can't approve: it would pay $10,250.02 against PO-5107, but the PO lines it bills come to "
        "$10,000.00 and only $250.00 of its price tolerance is left, so at most $10,250.00 can be approved. "
        "Ask the buyer to amend the PO first, or reject it and ask the vendor for a corrected invoice.")
    # Tax is paid on top of the PO, so it never counts against it.
    assert refusal("11075.00", tax="825.00") is None
    assert refusal("11075.02", tax="825.00").startswith(
        "Can't approve: it would pay $10,250.02 before tax against PO-5107, but")

    # Approving CS-7702 accepts its $240 fee, which uses $240 of PO-5107's tolerance:
    # a later charge on the same PO has only $10.00 of room left.
    run = run_sample(client, "corwin-7702")
    response = client.post(f"/api/runs/{run['id']}/review", json={"action": "approve", "note": "Fee agreed"})
    assert response.status_code == 200
    assert refusal("10.00", allocations=[]) is None
    assert refusal("10.02", allocations=[]) == (
        "Can't approve: it would pay $10.02 against PO-5107, but the PO lines it bills come to "
        "$0.00 and only $10.00 of its price tolerance is left, so at most $10.00 can be approved. "
        "Ask the buyer to amend the PO first, or reject it and ask the vendor for a corrected invoice.")


def test_nothing_to_post_without_an_amount():
    # A held invoice whose amount wasn't read can only be rejected: approving would post $0.00.
    from app import pipeline, seed
    amounts = {"details": {"proposed_posting": {"allocations": [], "price_drift": "0", "net_value": "0"}}}
    vendor, po = seed.VENDORS[0], seed.po_by_number("PO-8812")
    assert pipeline._ledger_entry({"invoice_number": "X"}, vendor, po, {"amount": None}, amounts) is None
    assert pipeline._ledger_entry({"invoice_number": "X"}, vendor, po, {"amount": "1.00"}, amounts) is not None


def test_review_without_vendor_can_only_reject(client):
    run = run_sample(client, "halberd-2210")
    assert outcome(run) == ("needs_review", "vendor_unknown")
    assert run["review_actions"] == ["reject"]
    url = f"/api/runs/{run['id']}/review"
    ledger_before = client.get("/api/data").json()["ledger"]
    assert client.post(url, json={"action": "approve", "note": "ok"}).status_code == 400
    response = client.post(url, json={"action": "reject", "note": "Not an approved supplier"})
    assert response.status_code == 200 and response.json()["review"]["status"] == "rejected"
    assert client.get("/api/data").json()["ledger"] == ledger_before


def test_uploads(client):
    assert client.post("/api/runs", files={"file": ("notes.txt", b"hello", "text/plain")}).status_code == 400
    assert client.post("/api/runs", files={"file": ("empty.pdf", b"", "application/pdf")}).status_code == 400

    # A ".pdf" that isn't a PDF gets in, and the receive stage rejects it.
    response = client.post("/api/runs", files={"file": ("broken.pdf", b"not a pdf", "application/pdf")})
    assert response.status_code == 202
    run = wait_for(client, response.json()["id"])
    assert outcome(run) == ("rejected", "unreadable_file")
    assert [s["status"] for s in run["stages"]] == ["done"] + ["skipped"] * 6 + ["done"]

    # A real invoice uploaded by hand runs like the sample, and its file can be viewed.
    pdf = (ROOT / "samples" / "Ashlow_Print_Invoice_INV-30418.pdf").read_bytes()
    response = client.post("/api/runs", files={"file": ("C:\\fakepath\\ashlow.pdf", pdf, "application/pdf")})
    run = wait_for(client, response.json()["id"])
    assert outcome(run) == ("approved", None)
    assert run["file_name"] == "ashlow.pdf" and run["source"] == "upload"
    file_response = client.get(f"/api/runs/{run['id']}/file")
    assert file_response.content == pdf and file_response.headers["content-type"] == "application/pdf"


def test_request_bodies_are_capped_while_they_arrive(client):
    # Refused with 413 before the body is read: a file over the upload limit, or a huge JSON body.
    big = b"%PDF-1.7\n" + b"0" * (settings.max_upload_mb * 1024 * 1024 + 100_000)
    assert client.post("/api/runs", files={"file": ("big.pdf", big, "application/pdf")}).status_code == 413
    run = run_sample(client, "corwin-7702")
    response = client.post(f"/api/runs/{run['id']}/review", json={"action": "reject", "note": "x" * 100_000})
    assert response.status_code == 413
    assert client.get(f"/api/runs/{run['id']}").json()["review"]["status"] == "open"


def test_an_unexpected_error_ends_the_run_without_leaking_details(client, monkeypatch):
    from app import checks

    def broken(inv, info):
        raise ValueError("SELECT secret FROM somewhere")
    monkeypatch.setattr(checks, "check_reading", broken)
    run = run_sample(client, "ashlow-30418")
    assert run["status"] == "error" and run["decision"] is None
    assert "secret" not in run["error"] and "ValueError" in run["error"]
    assert "secret" not in str(run["stages"])
    assert client.get("/api/data").json()["ledger"][-1]["invoice_number"] != "INV-30418"  # nothing posted


def test_read_endpoints(client):
    config = client.get("/api/config").json()
    assert config["reader"]["mode"] == "text"
    assert config["tolerance"] == {"pct": "3", "cap": "250.00"} and config["epoch"] == 1
    assert (config["max_upload_mb"], config["max_pages"]) == (10, 10)  # shown in the upload hint

    samples = client.get("/api/samples").json()
    assert [s["order"] for s in samples] == sorted(s["order"] for s in SAMPLES)
    assert client.get(f"/api/samples/{samples[0]['id']}/file").content.startswith(b"%PDF")
    assert client.get("/api/samples/nope/file").status_code == 404

    pos = {po["number"]: po for po in client.get("/api/data").json()["purchase_orders"]}
    assert pos["PO-4418"]["remaining_value"] == "16800.00"  # the deposit is already billed
    assert pos["PO-2207"]["lines"][0]["remaining_qty"] == "400"

    run = run_sample(client, "corwin-statement")
    listing = client.get("/api/runs").json()
    runs = listing["runs"]
    assert runs[0]["id"] == run["id"] and runs[0]["decision_status"] == "rejected"
    assert listing["epoch"] == runs[0]["epoch"] == 1  # the dashboard marks runs from before a reset
    assert client.get("/api/runs?status=approved").json()["runs"] == []
    assert client.get("/api/runs?status=bogus").status_code == 400
    assert client.get("/api/runs/999").status_code == 404


def test_ai_read_limit(client, monkeypatch):
    """Over AI_READS_PER_HOUR the read stage holds instead of calling the AI."""
    class NoCallAIReader(reader.AIReader):
        def read(self, pdf_bytes, pdf_info=None):
            raise AssertionError("the AI must not be called over the limit")

    monkeypatch.setattr(settings, "ai_reads_per_hour", 0)
    monkeypatch.setattr(reader, "get_reader", NoCallAIReader)
    run = run_sample(client, "ashlow-30418")
    assert outcome(run) == ("needs_review", "read_failed")
    assert run["stages"][1]["summary"] == "AI reader hourly limit reached"
