from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from afterread.api.errors import problem
from afterread.api.main import create_app


def test_problem():
    p = problem(503, "DB_UNAVAILABLE", "00000000-0000-4000-8000-000000000001")
    assert p["type"] == "/problems/db-unavailable"
    assert "detail" not in p


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("AFTERREAD_DATABASE_URL", raising=False)
    app = create_app()

    @app.get("/item/{value}")
    def item(value: int):
        if value:
            raise HTTPException(403, "private")
        raise RuntimeError("private")

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.mark.parametrize("path, status", [
    ("/health/ready", 503),
    ("/missing", 404),
    ("/item/1", 403),
    ("/item/private", 422),
    ("/item/0", 500),
])
def test_problem_response(client, path, status):
    response = client.get(path)
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert set(body) == {"type", "status", "code", "title", "request_id"}
    assert body["status"] == status
    assert "private" not in response.text
    assert UUID(body["request_id"]).version == 4
    assert client.get(path).json()["request_id"] != body["request_id"]


def test_method_not_allowed(client):
    response = client.post("/health/ready")
    assert response.status_code == 405
    assert "GET" in response.headers["allow"]
    assert response.json()["status"] == 405
