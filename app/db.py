"""Database: tables, first-start seeding, demo reset, runs and the ledger.

SQLAlchemy Core (no ORM), so the same code runs on SQLite (the default) and on
Postgres (when DATABASE_URL points at one). Storage conventions:
- timestamps are ISO-8601 UTC text, e.g. "2026-12-02T09:30:00.123+00:00";
- money is exact decimal text ("4827.95"), never a float;
- values that come from a document are Text, so an odd value can't overflow a column;
- JSON columns hold plain JSON: Decimals are turned into strings first (jsonable).

Functions here never take LEDGER_LOCK themselves; the callers that read the
ledger and then write to it (pipeline, review, reset) hold it around the whole step.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from decimal import Decimal

import sqlalchemy as sa

from app import seed
from app.checks import norm_invoice_number
from app.config import settings

# Held while a run checks duplicates/PO balances and posts, and during reviews and
# resets, so two invoices can never both spend the same PO balance. It is an
# in-memory lock, which is enough because the app runs as a single process.
LEDGER_LOCK = threading.Lock()

metadata = sa.MetaData()

meta = sa.Table(
    "meta", metadata,
    sa.Column("key", sa.String(40), primary_key=True),  # "epoch", "last_reset_at"
    sa.Column("value", sa.Text),
)

# Uploaded PDFs, stored once per content hash.
files = sa.Table(
    "files", metadata,
    sa.Column("sha256", sa.String(64), primary_key=True),
    sa.Column("name", sa.Text),
    sa.Column("size", sa.Integer),
    sa.Column("content", sa.LargeBinary),
    sa.Column("created_at", sa.String(40)),
)

runs = sa.Table(
    "runs", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("created_at", sa.String(40)),
    sa.Column("finished_at", sa.String(40)),
    sa.Column("status", sa.String(10)),           # running | done | error
    sa.Column("file_name", sa.Text),
    sa.Column("file_sha256", sa.String(64)),
    sa.Column("source", sa.String(10)),           # upload | sample
    sa.Column("sample_id", sa.String(40)),
    sa.Column("reader", sa.String(10)),           # ai | text
    sa.Column("epoch", sa.Integer),               # demo epoch the run was checked in
    sa.Column("stages", sa.JSON),                 # the 8 stage records, saved as they finish
    sa.Column("extracted", sa.JSON),              # invoice fields as read from the PDF
    sa.Column("decision", sa.JSON),
    sa.Column("decision_status", sa.String(20)),  # approved | needs_review | rejected
    sa.Column("vendor", sa.Text),                 # copies of decision fields for the dashboard
    sa.Column("invoice_number", sa.Text),
    sa.Column("po_number", sa.Text),
    sa.Column("amount", sa.Text),
    sa.Column("duration_ms", sa.Integer),
    sa.Column("review", sa.JSON),                 # {status: open|approved|rejected|closed_by_reset, ...}
    sa.Column("error", sa.Text),
)

# Invoices posted against POs: the opening rows from seed.py, plus every
# approved run or review. PO balances and duplicate checks are computed from it.
ledger = sa.Table(
    "ledger", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("vendor_id", sa.String(20)),
    sa.Column("invoice_number", sa.Text),
    sa.Column("invoice_number_norm", sa.Text),
    sa.Column("po_number", sa.Text),
    sa.Column("invoice_date", sa.Text),
    sa.Column("service_month", sa.Text),
    sa.Column("kind", sa.String(10)),             # invoice | deposit
    sa.Column("amount_payable", sa.Text),
    sa.Column("tax_amount", sa.Text),
    sa.Column("price_drift", sa.Text),
    sa.Column("allocations", sa.JSON),            # [{line, qty, value}] at PO prices
    sa.Column("source", sa.String(10)),           # opening | run | review
    sa.Column("run_id", sa.Integer),
    sa.Column("note", sa.Text),
    sa.Column("posted_at", sa.String(40)),
)

engine: sa.Engine | None = None  # set by init()


# ---- helpers -----------------------------------------------------------------

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def jsonable(value):
    """Copy of `value` that can be stored or sent as JSON: Decimal("4827.95") -> "4827.95"."""
    if isinstance(value, Decimal):
        return format(value, "f")  # "f" never switches to exponent notation
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    return value


def _money(value) -> str:
    """Ledger money as stored: two decimals ("0.00", "4827.95"), from a Decimal or text."""
    return format(Decimal(value or 0).quantize(Decimal("0.01")), "f")


def _to_decimal(text):
    return None if text is None else Decimal(text)


def _get_meta(conn, key):
    return conn.execute(sa.select(meta.c.value).where(meta.c.key == key)).scalar()


def _set_meta(conn, key, value):
    if conn.execute(meta.update().where(meta.c.key == key).values(value=value)).rowcount == 0:
        conn.execute(meta.insert().values(key=key, value=value))


# ---- startup and reset ---------------------------------------------------------

def init(url: str | None = None) -> None:
    """Connect, create missing tables, and seed the opening ledger on the very first start."""
    global engine
    url = url or settings.database_url
    if url.startswith("sqlite:///"):  # create the folder that will hold the SQLite file
        folder = os.path.dirname(url[len("sqlite:///"):])
        if folder:
            os.makedirs(folder, exist_ok=True)
    # pre_ping replaces connections a hosted Postgres has dropped while idle
    engine = sa.create_engine(url, pool_pre_ping=True)
    metadata.create_all(engine)
    with engine.begin() as conn:
        if _get_meta(conn, "epoch") is None:
            _insert_opening_ledger(conn)
            _set_meta(conn, "epoch", "1")
        # A run's thread dies with the server, so a "running" run left over from
        # before this start can never finish: mark it as an error.
        conn.execute(
            runs.update().where(runs.c.status == "running").values(
                status="error", finished_at=now_iso(),
                error="The server restarted while this run was in progress."))


def reset() -> int:
    """Restore the opening ledger and start a new epoch, in one transaction.

    Open reviews are closed (they were checked against the old ledger).
    Run history is kept. The caller holds LEDGER_LOCK.
    """
    with engine.begin() as conn:
        conn.execute(ledger.delete())
        _insert_opening_ledger(conn)
        epoch = int(_get_meta(conn, "epoch")) + 1
        _set_meta(conn, "epoch", str(epoch))
        _set_meta(conn, "last_reset_at", now_iso())
        for run in _runs_with_open_review(conn):
            review = {**run["review"], "status": "closed_by_reset", "closed_at": now_iso()}
            conn.execute(runs.update().where(runs.c.id == run["id"]).values(review=review))
    return epoch


def get_state() -> dict:
    """Current epoch (each reset adds one) and when the last reset happened."""
    with engine.connect() as conn:
        return {"epoch": int(_get_meta(conn, "epoch")),
                "last_reset_at": _get_meta(conn, "last_reset_at")}


# ---- ledger --------------------------------------------------------------------

def _ledger_values(entry: dict, source: str, run_id: int | None) -> dict:
    """A ledger entry in the form it is stored. Money may arrive as Decimal or, from a
    saved review, as text; both are stored the same way."""
    return {
        "vendor_id": entry["vendor_id"],
        "invoice_number": entry["invoice_number"],
        "invoice_number_norm": norm_invoice_number(entry["invoice_number"]),
        "po_number": entry["po_number"],
        "invoice_date": entry.get("invoice_date"),
        "service_month": entry.get("service_month"),
        "kind": entry.get("kind") or "invoice",
        "amount_payable": _money(entry["amount_payable"]),
        "tax_amount": _money(entry.get("tax_amount")),
        "price_drift": _money(entry.get("price_drift")),
        "allocations": jsonable(entry.get("allocations") or []),
        "source": source,
        "run_id": run_id,
        "note": entry.get("note"),
        "posted_at": now_iso(),
    }


def _insert_opening_ledger(conn) -> None:
    conn.execute(ledger.insert(), [_ledger_values(e, "opening", None) for e in seed.OPENING_LEDGER])


def save_outcome(run_id: int, values: dict, entry: dict | None = None, source: str = "run") -> int | None:
    """Save a run's decision or review (`values` are run columns) and, for an approval,
    post `entry` to the ledger, all in one transaction: an approval is never recorded
    without its ledger row, or the other way round. Returns the new ledger row id, or
    None when nothing was posted. Caller holds LEDGER_LOCK."""
    with engine.begin() as conn:
        ledger_id = None
        if entry is not None:
            result = conn.execute(ledger.insert().values(_ledger_values(entry, source, run_id)))
            ledger_id = result.inserted_primary_key[0]
            if values.get("review"):  # an approved review records the ledger row it created
                values = {**values, "review": {**values["review"], "ledger_id": ledger_id}}
        conn.execute(runs.update().where(runs.c.id == run_id).values(
            **{key: jsonable(value) for key, value in values.items()}))
    return ledger_id


def get_ledger() -> list[dict]:
    """All ledger rows, oldest first, with money and quantities back as Decimal."""
    with engine.connect() as conn:
        rows = conn.execute(sa.select(ledger).order_by(ledger.c.id)).mappings().all()
    out = []
    for row in rows:
        row = dict(row)
        for key in ("amount_payable", "tax_amount", "price_drift"):
            row[key] = _to_decimal(row[key])
        row["allocations"] = [{**a, "qty": Decimal(a["qty"]), "value": Decimal(a["value"])}
                              for a in row["allocations"] or []]
        out.append(row)
    return out


# ---- files and runs --------------------------------------------------------------

def save_file(sha256: str, name: str, content: bytes) -> None:
    """Store an uploaded PDF unless the same content is already stored."""
    try:
        with engine.begin() as conn:
            conn.execute(files.insert().values(sha256=sha256, name=name, size=len(content),
                                               content=content, created_at=now_iso()))
    except sa.exc.IntegrityError:
        pass  # same bytes uploaded before: one copy is enough


def get_file(sha256: str) -> bytes | None:
    with engine.connect() as conn:
        return conn.execute(sa.select(files.c.content).where(files.c.sha256 == sha256)).scalar()


def create_run(**values) -> int:
    """Insert a run (status "running") in the current epoch; returns its id."""
    with engine.begin() as conn:
        epoch = int(_get_meta(conn, "epoch"))
        result = conn.execute(runs.insert().values(
            created_at=now_iso(), status="running", epoch=epoch,
            **{key: jsonable(value) for key, value in values.items()}))
        return result.inserted_primary_key[0]


def update_run(run_id: int, **values) -> None:
    with engine.begin() as conn:
        conn.execute(runs.update().where(runs.c.id == run_id).values(
            **{key: jsonable(value) for key, value in values.items()}))


def get_run(run_id: int) -> dict | None:
    with engine.connect() as conn:
        row = conn.execute(sa.select(runs).where(runs.c.id == run_id)).mappings().first()
    return dict(row) if row else None


# The small columns, for lists, stats and duplicate checks (no stages or extracted fields).
_SUMMARY_COLUMNS = [runs.c.id, runs.c.created_at, runs.c.finished_at, runs.c.status,
                    runs.c.file_name, runs.c.file_sha256, runs.c.epoch, runs.c.vendor,
                    runs.c.invoice_number, runs.c.po_number, runs.c.amount, runs.c.decision,
                    runs.c.decision_status, runs.c.duration_ms, runs.c.review]


def list_runs(decision_status: str | None = None, limit: int | None = None,
              epoch: int | None = None) -> list[dict]:
    """Runs newest first, optionally only those with one decision status, or only
    those checked in one demo epoch (the dashboard totals count the current one)."""
    query = sa.select(*_SUMMARY_COLUMNS).order_by(runs.c.id.desc()).limit(limit)
    if decision_status:
        query = query.where(runs.c.decision_status == decision_status)
    if epoch is not None:
        query = query.where(runs.c.epoch == epoch)
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]


def _runs_with_open_review(conn) -> list[dict]:
    # The review status sits inside a JSON column; JSON queries differ between
    # SQLite and Postgres, so fetch the needs_review runs and filter here.
    query = sa.select(*_SUMMARY_COLUMNS).where(runs.c.decision_status == "needs_review").order_by(runs.c.id)
    rows = [dict(row) for row in conn.execute(query).mappings()]
    return [row for row in rows if (row["review"] or {}).get("status") == "open"]


def count_runs_before(epoch: int) -> int:
    """How many runs were checked before `epoch` began: history a reset keeps but no longer counts."""
    query = sa.select(sa.func.count()).select_from(runs).where(runs.c.epoch < epoch)
    with engine.connect() as conn:
        return conn.execute(query).scalar() or 0


def runs_with_open_review() -> list[dict]:
    """Runs still waiting for a human decision (reset closes them, so all are in the current epoch)."""
    with engine.connect() as conn:
        return _runs_with_open_review(conn)


def runs_with_file(sha256: str, exclude_id: int) -> list[dict]:
    """Earlier runs of exactly the same file (same bytes)."""
    query = (sa.select(*_SUMMARY_COLUMNS)
             .where(runs.c.file_sha256 == sha256, runs.c.id != exclude_id).order_by(runs.c.id))
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(query).mappings()]
