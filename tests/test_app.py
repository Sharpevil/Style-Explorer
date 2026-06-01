"""Route smoke tests via FastAPI TestClient."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz() -> None:
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_index_renders() -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert "Style Explorer" in r.text  # topbar brand / title
    assert "action-card" in r.text     # the guided home hub


def test_forge_status_partial_renders() -> None:
    # Returns a badge regardless of whether Forge is up (graceful).
    r = client.get("/forge/status")
    assert r.status_code == 200
    assert "badge" in r.text
