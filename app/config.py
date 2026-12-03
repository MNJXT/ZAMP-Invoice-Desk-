"""Settings, read from environment variables when the app starts.

Every setting has a default, so the app runs with no configuration at all:
SQLite in ./data and the text parser (no AI key needed), with every action open
(a local demo). A public deployment can set DEMO_READONLY=1 to turn off reviews and
uploads (samples and Reset stay open), and ADMIN_TOKEN to let one person still use them.
Tests may change attributes on `settings` directly (e.g. with pytest's monkeypatch).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

log = logging.getLogger(__name__)

# Friendly names for the reader chip and run summaries; other ids are shown as they are.
MODEL_NAMES = {"claude-opus-5-5": "Claude Opus 5.5"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")  # the API's effort levels


def model_name(model_id: str | None) -> str:
    return MODEL_NAMES.get(model_id, model_id or "AI model")


@dataclass
class Settings:
    anthropic_api_key: str | None = None
    reader: str = "auto"  # auto | ai | text  (auto = the AI reader when a key is set)
    ai_model: str = "claude-opus-5-5"
    ai_effort: str = "medium"
    database_url: str = "sqlite:///./data/invoice_desk.db"
    max_upload_mb: int = 10
    max_pages: int = 10
    ai_reads_per_hour: int = 60
    demo_readonly: bool = False  # True: reviews and uploads are refused (samples and reset still work)
    admin_token: str | None = None  # in read-only mode, an X-Admin-Token header with this value still gets in

    @property
    def reader_mode(self) -> str:
        """The reader new runs use: "ai" or "text"."""
        if self.reader in ("ai", "text"):
            return self.reader
        return "ai" if self.anthropic_api_key else "text"

    @property
    def reader_label(self) -> str:
        """Text for the reader chip in the top bar."""
        if self.reader_mode == "ai":
            return f"AI reader: {model_name(self.ai_model)}"
        if self.anthropic_api_key:
            return "Text parser — AI reader turned off"
        return "Text parser — no AI key"


def database_url(url: str) -> str:
    """Hosts hand out postgres:// URLs; SQLAlchemy needs the driver named (psycopg 3)."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def load_settings(env=None) -> Settings:
    """Build Settings from environment variables (or any dict, for tests)."""
    env = os.environ if env is None else env
    default = Settings()

    def text(name, fallback):
        return (env.get(name) or "").strip() or fallback

    def number(name, fallback):
        try:
            return int(text(name, fallback))
        except ValueError:  # a typo in an env var shouldn't stop the app
            return fallback

    def flag(name, fallback, unrecognised):
        value = text(name, "").lower()
        if value in ("1", "true", "yes", "on"):
            return True
        if value in ("0", "false", "no", "off"):
            return False
        if value:  # set but not understood: take the safe side and say so
            log.warning("%s=%r is not understood (use 1 or 0); treating it as %s",
                        name, value, "on" if unrecognised else "off")
            return unrecognised
        return fallback  # unset: keep the default

    def token(name):
        value = text(name, None)
        if value and not value.isascii():  # HTTP headers can't carry it reliably: nobody could match
            log.warning("%s has non-ASCII characters and is ignored; use an ASCII-only token", name)
            return None
        return value

    reader = text("READER", default.reader).lower()
    effort = text("AI_EFFORT", default.ai_effort).lower()  # a typo would make every AI read fail
    return Settings(
        anthropic_api_key=text("ANTHROPIC_API_KEY", None),
        reader=reader if reader in ("auto", "ai", "text") else "auto",
        ai_model=text("AI_MODEL", default.ai_model),
        ai_effort=effort if effort in EFFORTS else default.ai_effort,
        database_url=database_url(text("DATABASE_URL", default.database_url)),
        max_upload_mb=number("MAX_UPLOAD_MB", default.max_upload_mb),
        max_pages=number("MAX_PAGES", default.max_pages),
        ai_reads_per_hour=number("AI_READS_PER_HOUR", default.ai_reads_per_hour),
        # A typo in the public demo's lock fails closed (read-only), never open.
        demo_readonly=flag("DEMO_READONLY", default.demo_readonly, unrecognised=True),
        admin_token=token("ADMIN_TOKEN"),
    )


settings = load_settings()
