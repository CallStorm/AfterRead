import pytest

from afterread.adapters import litellm
from afterread.modules.models.bindings import permitted_binding


def test_permitted_binding():
    known = ("chat", "provider-a", 1)
    assert permitted_binding(known, known, True)
    assert not permitted_binding(known, ("chat", "provider-b", 2), True)
    assert not permitted_binding(known, ("chat", "provider-a", 2), True)
    assert not permitted_binding(known, ("vision", "provider-a", 1), True)
    assert not permitted_binding(known, known, False)


def test_catalog_requires_unambiguous_identity(monkeypatch):
    monkeypatch.delenv("AFTERREAD_GATEWAY_BINDINGS_FILE", raising=False)
    row = dict(id="paper", purpose="chat", revision=1, recipient="North")
    rows = [row]
    monkeypatch.setattr(litellm, "_catalog", lambda: rows)
    assert litellm.resolve("paper", "chat", None) == ("chat", "North", 1)
    for other in [row, row | {"alias": "other"}, {"id": "paper"}]:
        rows[:] = [row, other]
        with pytest.raises(litellm.UnverifiedBinding):
            litellm.resolve("paper", "chat", None)


def test_plaintext_remote_catalog_is_rejected_before_connection(monkeypatch):
    monkeypatch.setenv(
        "AFTERREAD_GATEWAY_CATALOG_URL", "http://example.invalid/catalog"
    )
    monkeypatch.setenv("AFTERREAD_GATEWAY_KEY", "test-only")
    monkeypatch.setattr(
        litellm, "HTTPConnection", lambda *a, **kw: pytest.fail("connection")
    )
    with pytest.raises(litellm.GatewayUnavailable):
        litellm.resolve("paper", "chat", None)
