"""Smoke test: every page the demo shows is served, with its script and the markers it needs."""
import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import settings


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # The same temporary-database setup as tests/test_pipeline.py: nothing is written to data/.
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{(tmp_path / 'pages.db').as_posix()}")
    monkeypatch.setattr(settings, "reader", "text")
    with TestClient(main.app) as c:  # runs startup: tables + opening ledger
        yield c


@pytest.mark.parametrize("path, script, marker", [
    ("/", "/static/index.js", 'id="dropzone"'),
    ("/dashboard", "/static/dashboard.js", 'data-page="dashboard"'),
    ("/data", "/static/data.js", 'id="reset-open"'),
    ("/how", "/static/app.js", "How it works"),
    ("/runs/1", "/static/run.js", 'data-page="detail"'),
])
def test_page_is_served_with_its_script(client, path, script, marker):
    page = client.get(path)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert script in page.text and marker in page.text
    assert client.get(script).status_code == 200


def test_static_assets_are_served(client):
    for asset in ("/static/app.css", "/static/app.js", "/static/favicon.svg"):
        assert client.get(asset).status_code == 200


def test_read_only_and_reset_wiring_in_the_scripts(client):
    """The page scripts use what the server sends: chips count stats.listed, a held run's
    review_locked turns the form off, and Reset is never disabled on the Data page."""
    dashboard = client.get("/static/dashboard.js").text
    assert "stats.listed" in dashboard
    assert "'Since the last reset' : null" in dashboard  # joined with the error count, not replaced
    assert "run.review_locked" in client.get("/static/app.js").text
    data = client.get("/static/data.js").text
    assert "demo_readonly" not in data and "reset is turned off" not in data.lower()
