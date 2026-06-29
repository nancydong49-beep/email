from __future__ import annotations

import pytest


pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from app.main import create_app


def test_internal_routes_require_api_key_when_configured(monkeypatch) -> None:
    monkeypatch.setenv("EMAILSKILL_API_KEY", "top-secret")
    monkeypatch.setattr(
        "app.api.routes.email_orders.EmailOrderService.runtime_status",
        lambda self, **kwargs: {"status": "ok"},
    )

    client = TestClient(create_app())
    response = client.get("/email-orders/status")

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid API key"


def test_internal_routes_accept_matching_api_key(monkeypatch) -> None:
    monkeypatch.setenv("EMAILSKILL_API_KEY", "top-secret")
    monkeypatch.setattr(
        "app.api.routes.email_orders.EmailOrderService.runtime_status",
        lambda self, **kwargs: {"status": "ok"},
    )

    client = TestClient(create_app())
    response = client.get("/email-orders/status", headers={"x-api-key": "top-secret"})

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_route_stays_open_without_api_key(monkeypatch) -> None:
    monkeypatch.setenv("EMAILSKILL_API_KEY", "top-secret")

    client = TestClient(create_app())
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
