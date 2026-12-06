"""Shared fixtures: an isolated SQLite file per test, offline mode (no Gemini key) and demo mode on."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update({"M4_TICK_SECONDS": "0", "M4_DEMO_MODE": "1", "GEMINI_API_KEY": "", "M4_LLM": "off"})

import app as host_app  # noqa: E402  (imported after the environment is prepared)
from fastapi.testclient import TestClient  # noqa: E402

from module4 import store, workflow  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(host_app, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setenv("M4_DEMO_MODE", "1")
    store.reset_clock_cache()
    workflow.reset_throttle()
    host_app.seed_users()
    with TestClient(host_app.app) as test_client:
        yield test_client


def login(client, email: str, password: str) -> dict[str, str]:
    response = client.post("/api/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


@pytest.fixture()
def company(client):
    return login(client, "company@leadassist.local", "company123")


@pytest.fixture()
def customer(client):
    return login(client, "client@leadassist.local", "client123")


@pytest.fixture()
def seeded(client, company):
    response = client.post("/api/m4/demo/seed", headers=company)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture()
def manager(client, seeded):
    return login(client, "manager@leadassist.local", "manager123")
