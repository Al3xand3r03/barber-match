"""Shared fixtures: every test gets its own database, trace file and upload folder,
with the clock frozen on Thursday 2026-12-03 at 9:00 (so Saturday 2 pm is 53 hours away)."""
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Importing app loads .env, which may hold a real Gemini key. Import it here, once, so the
# fixture below can remove the key afterwards: tests never call the real API.
import app as app_module  # noqa: E402
from services import barbers, clock, trace  # noqa: E402

THURSDAY_9AM = datetime(2026, 12, 3, 9, 0)


@pytest.fixture(autouse=True)
def no_real_gemini(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture()
def app(tmp_path, monkeypatch):
    clock.set_now(THURSDAY_9AM)
    trace.set_path(tmp_path / "trace.jsonl")
    monkeypatch.setattr(barbers, "UPLOADS", tmp_path / "uploads")
    application = app_module.create_app(db_path=tmp_path / "test.db", start_worker=False)
    application.config["TESTING"] = True
    yield application
    clock.set_now(None)


@pytest.fixture()
def client(app):
    return app.test_client()


def login(client, user_id):
    r = client.post("/api/login", json={"user_id": user_id})
    assert r.status_code == 200, r.get_json()
    return client
