from threading import Event

import pytest
from fastapi.testclient import TestClient

from afterread.api.health import ready
from afterread.api.main import create_app


def test_ready():
    assert ready(True, True)
    assert not ready(True, False)
    assert not ready(False, True)


@pytest.mark.parametrize(
    "url",
    [None, "", "invalid-test-secret", "postgresql://user:test-secret@127.0.0.1:1/missing"],
)
def test_unavailable_database(monkeypatch, caplog, url):
    if url is None:
        monkeypatch.delenv("AFTERREAD_DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("AFTERREAD_DATABASE_URL", url)

    with TestClient(create_app()) as client:
        assert client.get("/health/live").status_code == 200
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert "test-secret" not in response.text + caplog.text


def test_slow_database_misses_readiness_deadline(monkeypatch):
    release = Event()

    def delayed_success(url):
        release.wait(2)
        return True

    monkeypatch.setattr("afterread.api.main.READY_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr("afterread.api.main.database_ready", delayed_success)
    with TestClient(create_app()) as client:
        try:
            assert client.get("/health/ready").status_code == 503
        finally:
            release.set()
