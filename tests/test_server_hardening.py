"""The public demo's guards (DEMO_READONLY, ADMIN_TOKEN, no API docs) and the dashboard
totals, which count only the runs since the last "Reset demo data"."""
import asyncio
import logging

import pytest

from app import config, main
from app.config import settings
from app.main import READ_ONLY_REFUSALS

# The end-to-end tests' fixtures and helpers: a fresh database per test, no AI key needed.
import test_pipeline as e2e
from test_pipeline import ROOT, outcome, run_sample

client, sample_pdfs = e2e.client, e2e.sample_pdfs

ASHLOW_PDF = ROOT / "samples" / "Ashlow_Print_Invoice_INV-30418.pdf"


def test_read_only_settings_from_the_environment():
    cfg = config.load_settings({})
    assert (cfg.demo_readonly, cfg.admin_token) == (False, None)  # a local demo is unchanged
    for value in ("1", "true", "Yes", " on "):
        assert config.load_settings({"DEMO_READONLY": value}).demo_readonly is True
    for value in ("off", "0", "False", "", "   "):
        assert config.load_settings({"DEMO_READONLY": value}).demo_readonly is False
    assert config.load_settings({"ADMIN_TOKEN": "  s3cret "}).admin_token == "s3cret"


def test_a_typo_in_demo_readonly_fails_closed_with_a_warning(caplog):
    for value in ("enabled", "y", "readonly", "2"):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="app.config"):
            assert config.load_settings({"DEMO_READONLY": value}).demo_readonly is True
        assert "DEMO_READONLY" in caplog.text and "treating it as on" in caplog.text


def test_a_non_ascii_admin_token_is_rejected_with_a_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="app.config"):
        assert config.load_settings({"ADMIN_TOKEN": "p\u00e4ssw\u00f6rd"}).admin_token is None
    assert "ADMIN_TOKEN" in caplog.text and "ASCII" in caplog.text
    assert config.load_settings({"ADMIN_TOKEN": "abc-123_XYZ"}).admin_token == "abc-123_XYZ"


def test_api_docs_are_off(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_everything_is_open_by_default(client):
    assert client.get("/api/config").json()["demo_readonly"] is False
    assert client.post("/api/reset").status_code == 200
    run = run_sample(client, "corwin-7702")
    response = client.post(f"/api/runs/{run['id']}/review", json={"action": "reject", "note": "Not agreed"})
    assert response.status_code == 200


@pytest.fixture
def read_only(client, monkeypatch):
    monkeypatch.setattr(settings, "demo_readonly", True)
    return client


def test_read_only_demo_refuses_reviews_and_uploads(read_only):
    client = read_only
    assert client.get("/api/config").json()["demo_readonly"] is True
    assert set(READ_ONLY_REFUSALS) == {"review", "upload"}  # reset is not locked

    # The samples still run, with the same outcomes as the demo script.
    assert outcome(run_sample(client, "ashlow-30418")) == ("approved", None)
    held = run_sample(client, "corwin-7702")
    assert outcome(held) == ("needs_review", "charge_not_on_po")

    url = f"/api/runs/{held['id']}/review"
    response = client.post(url, json={"action": "approve", "note": "Rush fee agreed"})
    assert response.status_code == 403 and response.json()["detail"] == READ_ONLY_REFUSALS["review"]
    assert client.get(f"/api/runs/{held['id']}").json()["review"]["status"] == "open"

    pdf = ASHLOW_PDF.read_bytes()
    response = client.post("/api/runs", files={"file": ("mine.pdf", pdf, "application/pdf")})
    assert response.status_code == 403 and response.json()["detail"] == READ_ONLY_REFUSALS["upload"]
    assert len(client.get("/api/runs").json()["runs"]) == 2  # no run was created


def test_admin_token_opens_a_read_only_demo(read_only, monkeypatch):
    client = read_only
    held = run_sample(client, "corwin-7702")
    url = f"/api/runs/{held['id']}/review"
    body = {"action": "reject", "note": "Not agreed"}

    # Without ADMIN_TOKEN set, no header gets in, not even an empty one.
    assert client.post(url, json=body, headers={"X-Admin-Token": ""}).status_code == 403

    monkeypatch.setattr(settings, "admin_token", "s3cret")
    assert client.post(url, json=body, headers={"X-Admin-Token": "wrong"}).status_code == 403
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json=body, headers={"X-Admin-Token": "s3cret"}).status_code == 200

    # The admin can still upload: the guard in front of the route lets the token through.
    pdf = ASHLOW_PDF.read_bytes()
    files = {"file": ("mine.pdf", pdf, "application/pdf")}
    assert client.post("/api/runs", files=files, headers={"X-Admin-Token": "wrong"}).status_code == 403
    response = client.post("/api/runs", files=files, headers={"X-Admin-Token": "s3cret"})
    assert response.status_code == 202
    e2e.wait_for(client, response.json()["id"])
    # A file over the 64 KB JSON cap (the 190 KB scan) still gets the upload route's own limit.
    scan = (ROOT / "samples" / e2e.SCAN["file"]).read_bytes()
    assert len(scan) > main.SMALL_BODY
    response = client.post("/api/runs", files={"file": ("scan.pdf", scan, "application/pdf")},
                           headers={"X-Admin-Token": "s3cret"})
    assert response.status_code == 202
    e2e.wait_for(client, response.json()["id"])


def test_read_only_demo_can_always_be_reset_and_played_again(read_only):
    # Reset only restores the opening ledger and keeps history, so anyone may press it:
    # the next visitor gets the scripted outcomes, not "Already processed".
    client = read_only
    assert outcome(run_sample(client, "ashlow-30418")) == ("approved", None)
    again = run_sample(client, "ashlow-30418")
    assert outcome(again) == ("rejected", "duplicate_exact")
    held = run_sample(client, "corwin-7702")
    assert outcome(held) == ("needs_review", "charge_not_on_po")

    assert client.post("/api/reset").json() == {"ok": True, "epoch": 2}  # no token needed
    assert outcome(run_sample(client, "ashlow-30418")) == ("approved", None)
    assert outcome(run_sample(client, "corwin-7702")) == ("needs_review", "charge_not_on_po")
    assert client.get(f"/api/runs/{held['id']}").json()["review"]["status"] == "closed_by_reset"
    stats = client.get("/api/stats").json()
    assert (stats["total"], stats["open_reviews"], stats["before_reset"]) == (2, 1, 3)
    assert len(client.get("/api/runs").json()["runs"]) == 5  # the history is kept


def test_read_only_upload_is_refused_before_the_body_is_read(read_only):
    # A file over the cap gets the read-only message, not 413 Content Too Large.
    big = b"%PDF-1.4\n" + b"0" * (settings.max_upload_mb * 1024 * 1024 + 1024)
    response = read_only.post("/api/runs", files={"file": ("big.pdf", big, "application/pdf")})
    assert response.status_code == 403 and response.json()["detail"] == READ_ONLY_REFUSALS["upload"]
    response = read_only.post("/api/runs/", files={"file": ("x.pdf", b"%PDF", "application/pdf")})
    assert response.status_code == 403  # a trailing slash goes the same way

    # At the ASGI level: the refusal is sent without receiving a single byte of the body.
    sent = []

    async def receive():
        raise AssertionError("the request body was read")

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
             "scheme": "http", "path": "/api/runs", "raw_path": b"/api/runs", "query_string": b"",
             "root_path": "", "headers": [(b"content-type", b"multipart/form-data; boundary=x"),
                                          (b"content-length", b"999999999")],
             "client": ("test", 1), "server": ("test", 80)}
    guard = main.ReadOnlyUploadGuard(None)  # never reaches the app
    asyncio.run(guard(scope, receive, send))
    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 403
    assert READ_ONLY_REFUSALS["upload"].encode() in b"".join(m.get("body", b"") for m in sent[1:])


def test_run_detail_says_when_the_review_is_locked(client, monkeypatch):
    held = run_sample(client, "corwin-7702")
    approved = run_sample(client, "ashlow-30418")
    detail = client.get(f"/api/runs/{held['id']}").json()
    assert detail["review_actions"] == ["approve", "reject"] and detail["review_locked"] is False

    monkeypatch.setattr(settings, "demo_readonly", True)
    detail = client.get(f"/api/runs/{held['id']}").json()
    assert detail["review_actions"] == ["approve", "reject"] and detail["review_locked"] is True
    # Nothing to review: nothing locked either.
    assert client.get(f"/api/runs/{approved['id']}").json()["review_locked"] is False


def test_dashboard_totals_count_only_the_current_epoch(client):
    # A rehearsal: one approval and one hold, then the review approves the hold.
    assert outcome(run_sample(client, "ashlow-30418")) == ("approved", None)
    held = run_sample(client, "corwin-7702")
    client.post(f"/api/runs/{held['id']}/review", json={"action": "approve", "note": "Rush fee agreed"})
    stats = client.get("/api/stats").json()
    assert (stats["total"], stats["approved"], stats["needs_review"], stats["before_reset"]) == (2, 1, 1, 0)
    assert stats["epoch"] == 1 and stats["since"] is None  # never reset: all-time
    assert stats["approved_amount"] == "15067.95"  # INV-30418 + CS-7702 approved on review

    client.post("/api/reset")
    stats = client.get("/api/stats").json()
    assert (stats["total"], stats["approved"], stats["needs_review"], stats["rejected"]) == (0, 0, 0, 0)
    assert (stats["open_reviews"], stats["errors"], stats["avg_duration_ms"]) == (0, 0, None)
    assert stats["approved_amount"] == "0.00"
    assert stats["epoch"] == 2 and stats["since"] and stats["before_reset"] == 2

    # The recording starts clean: the same invoice is approved again and counted once.
    run = run_sample(client, "ashlow-30418")
    assert outcome(run) == ("approved", None)
    stats = client.get("/api/stats").json()
    assert (stats["total"], stats["approved"], stats["approved_amount"]) == (1, 1, "4827.95")

    # The run list still shows the rehearsal, each run with the epoch it was checked in.
    listing = client.get("/api/runs").json()
    assert listing["epoch"] == 2
    assert [r["epoch"] for r in listing["runs"]] == [2, 1, 1]


def test_filter_chip_counts_match_the_run_list_after_a_reset(client):
    assert outcome(run_sample(client, "ashlow-30418")) == ("approved", None)
    assert outcome(run_sample(client, "corwin-7702")) == ("needs_review", "charge_not_on_po")
    assert outcome(run_sample(client, "ashlow-30418"))[0] == "rejected"
    client.post("/api/reset")

    stats = client.get("/api/stats").json()
    assert stats["total"] == 0  # the KPI tiles count the new epoch only
    listed = stats["listed"]  # the chips count what the list shows
    assert listed == {"total": 3, "approved": 1, "needs_review": 1, "rejected": 1}
    assert listed["total"] == len(client.get("/api/runs").json()["runs"])
    for status in ("approved", "needs_review", "rejected"):
        assert listed[status] == len(client.get(f"/api/runs?status={status}").json()["runs"])
