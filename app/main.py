"""HTTP API and page routes.

Routes stay thin: pipeline.py does the work and db.py stores it.
All money in responses is a string such as "10240.00".
"""
from __future__ import annotations

import hmac
import os
import re
from collections import Counter
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.datastructures import Headers

from app import checks, db, pipeline, seed
from app.config import settings
from app.sample_data import SAMPLES, sample_by_id

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"
SAMPLES_DIR = ROOT / "samples"
DECISIONS = ("approved", "needs_review", "rejected")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()  # create tables and seed the opening ledger on first start
    yield
    db.engine.dispose()  # close pooled database connections on shutdown


# Request bodies are capped while they arrive (413 before anything is read into memory or
# spooled to disk): 64 KB for JSON, and the upload route allows the file plus form overhead.
SMALL_BODY = 64 * 1024
UPLOAD_BODY = settings.max_upload_mb * 1024 * 1024 + SMALL_BODY

class _App(FastAPI):
    def build_middleware_stack(self):
        # The read-only upload guard (below) goes outside everything, the app-wide body cap
        # included: inside it, the cap would turn the 403 into 413 for any upload over 64 KB.
        return ReadOnlyUploadGuard(super().build_middleware_stack())


# No /docs, /redoc or /openapi.json: on a public demo they put Review and Upload one click away.
app = _App(title="Invoice Desk", lifespan=lifespan, max_body_size=SMALL_BODY,
              docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR, check_dir=False), name="static")


def _get_run(run_id: int) -> dict:
    run = db.get_run(run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return run


def _pdf_response(content: bytes, file_name: str) -> Response:
    # filename* (RFC 5987) copes with any characters in an uploaded file name;
    # nosniff stops a browser from treating a fake "PDF" as a web page.
    return Response(content, media_type="application/pdf", headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(file_name)}",
        "X-Content-Type-Options": "nosniff"})


# ---- read-only demo ---------------------------------------------------------------
# With DEMO_READONLY=1 (a public link) anyone can run the samples, look around and reset
# the demo data (reset only puts back the opening ledger and keeps the run history, so the
# demo can always be played again from the start), but nobody can decide a held invoice or
# upload a file of their own. ADMIN_TOKEN lets one person still do those, with an
# X-Admin-Token header.

READ_ONLY_REFUSALS = {
    "review": "Reviews are turned off on this read-only demo, so this invoice stays held. "
              "To approve or reject it, run the app locally.",
    "upload": "Uploads are turned off on this read-only demo. Run one of the sample invoices instead, "
              "or run the app locally to check your own PDF.",
}


def _is_admin(token: str | None) -> bool:
    """A request carrying the shared ADMIN_TOKEN (compared in constant time)."""
    return bool(settings.admin_token and token) and hmac.compare_digest(
        token.encode(), settings.admin_token.encode())


def _writable(action: str):
    """Route dependency: refuse `action` in read-only mode unless the admin token is sent."""
    def check(x_admin_token: str | None = Header(None)):
        if settings.demo_readonly and not _is_admin(x_admin_token):
            raise HTTPException(403, READ_ONLY_REFUSALS[action])
    return Depends(check)


class ReadOnlyUploadGuard:
    """Refuse a read-only upload before its body is read: a route dependency only runs after
    FastAPI has received and spooled the whole multipart form (up to MAX_UPLOAD_MB), and a
    file over the cap would get 413 instead of the read-only message. _App puts it outermost;
    the route keeps its dependency as well."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and settings.demo_readonly and scope["method"] == "POST"
                and scope["path"].rstrip("/") == "/api/runs"
                and not _is_admin(Headers(scope=scope).get("x-admin-token"))):
            refusal = JSONResponse({"detail": READ_ONLY_REFUSALS["upload"]}, status_code=403)
            await refusal(scope, receive, send)
            return
        await self.app(scope, receive, send)



# ---- config and samples ------------------------------------------------------------

@app.get("/api/config")
def get_config():
    return {
        "reader": {"mode": settings.reader_mode, "label": settings.reader_label},
        "tolerance": {"pct": str(seed.TOLERANCE_PCT), "cap": str(seed.TOLERANCE_CAP)},
        "currency": seed.CURRENCY,
        "buyer": seed.BUYER,
        "max_upload_mb": settings.max_upload_mb,
        "max_pages": settings.max_pages,
        "demo_readonly": settings.demo_readonly,  # the UI turns off Review and Upload (Reset stays)
        **db.get_state(),  # epoch, last_reset_at
    }


@app.get("/api/samples")
def list_samples():
    keys = ("id", "file", "label", "hint", "group", "order", "scan")
    return [{key: sample[key] for key in keys} for sample in sorted(SAMPLES, key=lambda s: s["order"])]


def _sample_path(sample_id: str) -> Path:
    sample = sample_by_id(sample_id)
    if sample is None:
        raise HTTPException(404, "Unknown sample")
    path = SAMPLES_DIR / sample["file"]
    if not path.is_file():
        raise HTTPException(404, "Sample PDF missing: run python tools/make_samples.py")
    return path


@app.get("/api/samples/{sample_id}/file")
def get_sample_file(sample_id: str):
    path = _sample_path(sample_id)
    return FileResponse(path, media_type="application/pdf", filename=path.name,
                        content_disposition_type="inline")


# ---- runs ------------------------------------------------------------------------

@app.post("/api/runs", status_code=202, max_body_size=UPLOAD_BODY, dependencies=[_writable("upload")])
def upload_run(file: UploadFile = File(...)):
    # Keep only the base name of whatever path the browser sent, without control
    # characters (Postgres can't store a NUL byte in a text column).
    name = re.sub(r"[\x00-\x1f\x7f]", "", file.filename or "")
    name = os.path.basename(name.replace("\\", "/"))[:200] or "upload.pdf"
    limit = settings.max_upload_mb * 1024 * 1024
    content = file.file.read(limit + 1)
    if not content:
        raise HTTPException(400, "The file is empty.")
    if len(content) > limit:
        raise HTTPException(400, f"The file is larger than {settings.max_upload_mb} MB.")
    # A .pdf name or PDF bytes gets in; whether it really opens is the receive stage's job.
    if not (name.lower().endswith(".pdf") or content.startswith(b"%PDF")):
        raise HTTPException(400, "Only PDF files are accepted.")
    return {"id": pipeline.submit(name, content, source="upload")}


@app.post("/api/runs/sample/{sample_id}", status_code=202)
def run_sample(sample_id: str):
    path = _sample_path(sample_id)
    return {"id": pipeline.submit(path.name, path.read_bytes(), source="sample", sample_id=sample_id)}


@app.get("/api/runs")
def list_runs(status: str | None = None, limit: int = 200):
    if status and status not in DECISIONS:
        raise HTTPException(400, f"status must be one of: {', '.join(DECISIONS)}")
    rows = db.list_runs(status, max(1, min(limit, 1000)))
    # Each run's epoch, and the current one: the dashboard marks runs from before a reset.
    return {"epoch": db.get_state()["epoch"], "runs": [{
        "id": r["id"], "created_at": r["created_at"], "file_name": r["file_name"],
        "vendor": r["vendor"], "invoice_number": r["invoice_number"], "po_number": r["po_number"],
        "amount": r["amount"], "decision_status": r["decision_status"],
        "headline": (r["decision"] or {}).get("headline"), "duration_ms": r["duration_ms"],
        "review_status": (r["review"] or {}).get("status"), "status": r["status"], "epoch": r["epoch"],
    } for r in rows]}


@app.get("/api/runs/{run_id}")
def get_run(run_id: int):
    run = _get_run(run_id)
    keys = ("id", "created_at", "finished_at", "status", "file_name", "source", "sample_id",
            "reader", "epoch", "duration_ms", "stages", "extracted", "decision", "review", "error")
    detail = {key: run[key] for key in keys}
    detail["review_actions"] = pipeline.review_actions(run, db.get_state()["epoch"])
    # Sent with the run, so the page never draws the review form before /api/config arrives.
    detail["review_locked"] = settings.demo_readonly and bool(detail["review_actions"])
    return detail


@app.get("/api/runs/{run_id}/file")
def get_run_file(run_id: int):
    run = _get_run(run_id)
    content = db.get_file(run["file_sha256"])
    if content is None:
        raise HTTPException(404, "File not found")
    return _pdf_response(content, run["file_name"])


class ReviewIn(BaseModel):
    action: str  # approve | reject
    note: str = ""
    reviewer: str = ""


@app.post("/api/runs/{run_id}/review", dependencies=[_writable("review")])
def review_run(run_id: int, body: ReviewIn):
    _get_run(run_id)  # 404 if missing
    if body.action not in ("approve", "reject"):
        raise HTTPException(400, "action must be approve or reject")
    try:
        pipeline.apply_review(run_id, body.action, body.note, body.reviewer)
    except pipeline.ReviewError as exc:
        raise HTTPException(400, str(exc))
    return get_run(run_id)


# ---- dashboard numbers and master data ----------------------------------------------

@app.get("/api/stats")
def get_stats():
    # The totals count only the current epoch, so runs from before "Reset demo data"
    # (a rehearsal) never reach the tiles; the run list still shows them, tagged.
    state = db.get_state()
    rows = db.list_runs(epoch=state["epoch"])
    decisions = Counter(r["decision_status"] for r in rows)
    durations = [r["duration_ms"] for r in rows if r["status"] == "done" and r["duration_ms"] is not None]
    # Cleared for payment: approved by the rules, or held and then approved by a person.
    cleared = [r for r in rows if r["decision_status"] == "approved" or (r["review"] or {}).get("status") == "approved"]
    approved_amount = sum((Decimal(r["amount"]) for r in cleared if r["amount"]), Decimal("0.00"))
    return {
        "total": len(rows),
        "approved": decisions["approved"],
        "needs_review": decisions["needs_review"],
        "rejected": decisions["rejected"],
        "errors": sum(1 for r in rows if r["status"] == "error"),
        "open_reviews": sum(1 for r in rows if (r["review"] or {}).get("status") == "open"),
        "avg_duration_ms": round(sum(durations) / len(durations)) if durations else None,
        "approved_amount": format(approved_amount, ".2f"),
        "epoch": state["epoch"],
        "since": state["last_reset_at"],  # None: never reset, so the totals are all-time
        "before_reset": db.count_runs_before(state["epoch"]),  # kept in the list, not counted
        # What the run list shows (every epoch), for the dashboard's filter chips.
        "listed": _listed_counts(),
    }


def _listed_counts() -> dict:
    listed = Counter(r["decision_status"] for r in db.list_runs())
    return {"total": sum(listed.values()), **{status: listed[status] for status in DECISIONS}}


@app.get("/api/data")
def get_data():
    ledger_rows = db.get_ledger()
    purchase_orders = [{**po, "vendor_name": seed.vendor_by_id(po["vendor_id"])["name"],
                        **checks.po_balance(po, ledger_rows)}  # total, billed, remaining (+ per line)
                       for po in seed.PURCHASE_ORDERS]
    return db.jsonable({"vendors": seed.VENDORS, "purchase_orders": purchase_orders,
                        "ledger": ledger_rows, **db.get_state()})


@app.post("/api/reset")  # open in read-only mode too: it only restores the opening ledger
def reset_demo():
    with db.LEDGER_LOCK:  # wait for any run that is mid-way through posting
        epoch = db.reset()
    return {"ok": True, "epoch": epoch}


# ---- pages (static HTML; the JavaScript calls the API) ------------------------------

def _page(file_name: str) -> FileResponse:
    path = STATIC_DIR / file_name
    if not path.is_file():
        raise HTTPException(404, "Page not found")
    return FileResponse(path, media_type="text/html")


@app.get("/", include_in_schema=False)
def page_run():
    return _page("index.html")


@app.get("/dashboard", include_in_schema=False)
def page_dashboard():
    return _page("dashboard.html")


@app.get("/data", include_in_schema=False)
def page_data():
    return _page("data.html")


@app.get("/how", include_in_schema=False)
def page_how():
    return _page("how.html")


@app.get("/runs/{run_id}", include_in_schema=False)
def page_run_detail(run_id: int):
    return _page("run.html")
