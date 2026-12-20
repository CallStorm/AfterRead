import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import psycopg
import pytest
from alembic import command
from test_members import ACTIVATE, activation, invite, keyed
from test_session import COOKIE, ORIGIN, PASSWORD, browser, login, token

from afterread.adapters.postgres import alembic_config, migrate, reader_transaction
from afterread.cli.bootstrap import bootstrap
from afterread.settings import database_url

MODELS = "/api/v1/models"
REGISTER = "/api/v1/admin/model-bindings"
DEFAULT = "/api/v1/admin/model-defaults"
PREF = "/api/v1/me/model-preferences"
CHAT = dict(purpose="chat", alias="short", recipient="provider-a")


@pytest.fixture
def gateway(monkeypatch):
    catalog = {"data": [CHAT | {"revision": 1}]}
    calls = []

    class Gateway(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.path, self.headers["Authorization"]))
            self.send_response(catalog.get("status", 200))
            self.end_headers()
            self.wfile.write(json.dumps(catalog).encode())

    with HTTPServer(("127.0.0.1", 0), Gateway) as server:
        monkeypatch.setenv(
            "AFTERREAD_GATEWAY_CATALOG_URL",
            f"http://127.0.0.1:{server.server_port}/catalog",
        )
        monkeypatch.setenv("AFTERREAD_GATEWAY_KEY", "test-secret")
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield catalog, calls
        finally:
            server.shutdown()
            thread.join()


def write(client, path, data, status=200, headers=None):
    method = client.post if path == REGISTER else client.put
    response = method(path, json=data, headers=headers or keyed(client))
    assert response.status_code == status, response.text
    assert "test-secret" not in response.text
    if status != 204:
        return response.json()
    assert not response.content


def toggle(admin, target, enabled=True, status=200):
    return write(
        admin,
        REGISTER + "/" + target["binding_id"] + "/status",
        {"enabled": enabled},
        status,
    )


@pytest.mark.parametrize("upgrade", [False, True])
def test_models(postgres, gateway, monkeypatch, upgrade):
    catalog, calls = gateway
    monkeypatch.setenv("AFTERREAD_ORIGIN", ORIGIN)
    if upgrade:
        command.upgrade(alembic_config(), "0303")
    else:
        migrate()
    bootstrap("alice", "甲", PASSWORD)
    with browser() as a, browser() as b:
        login(a)
        book = a.post(
            "/api/v1/books", headers=keyed(a), json={"title": "private"}
        ).json()
        if upgrade:
            migrate()
        assert b.get(MODELS).status_code == 401
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        assert a.get(MODELS).json() == {"items": []}
        write(b, REGISTER, CHAT, 403)
        write(a, REGISTER, CHAT, 422, token(a))
        assert calls == []
        headers = keyed(a)
        first = write(a, REGISTER, CHAT, 201, headers)
        assert not first["enabled"] and first["revision"] == 1
        assert write(a, REGISTER, CHAT, 201, headers) == first
        write(a, REGISTER, CHAT | {"alias": "another"}, 409, headers)
        assert calls == [("/catalog", "Bearer test-secret")]
        assert b.get(MODELS).json() == {"items": []}
        target = dict(purpose="chat", binding_id=first["binding_id"])
        write(b, DEFAULT, target, 403)
        toggle(b, target, status=403)
        write(b, PREF, target, 409)
        assert toggle(a, target)["enabled"]
        assert write(a, DEFAULT, target)["system_default"]
        write(b, PREF, target | {"purpose": "vision"}, 409)
        preference = keyed(b)
        write(b, PREF, target, 204, preference)
        assert b.get(MODELS).json()["items"][0]["personal_override"]
        assert not a.get(MODELS).json()["items"][0]["personal_override"]
        with psycopg.connect(database_url(), autocommit=True) as conn:
            with reader_transaction(conn, b.cookies[COOKIE]):
                assert conn.execute(
                    "SELECT count(*) FROM model_preferences"
                ).fetchone() == (1,)
                assert (
                    conn.execute("UPDATE model_bindings SET enabled=false").rowcount
                    == 0
                )
            with reader_transaction(conn, a.cookies[COOKIE]):
                assert conn.execute("DELETE FROM model_preferences").rowcount == 0
        catalog["status"] = 403
        write(b, PREF, target, 503)
        write(a, REGISTER, CHAT, 503)
        assert not toggle(a, target, False)["enabled"]
        catalog["status"] = 200
        catalog["data"][0]["recipient"] = "new"
        toggle(a, target, status=409)
        changed = CHAT | {"recipient": "new"}
        write(a, REGISTER, changed, 409)
        catalog["data"][0]["revision"] = 2
        second = write(a, REGISTER, changed, 201)
        toggle(a, second)
        assert write(a, DEFAULT, target | {"binding_id": second["binding_id"]})[
            "system_default"
        ]
        from afterread.api.models import resolve_choice
        from afterread.api.session import SessionError

        with psycopg.connect(database_url(), autocommit=True) as conn:
            with reader_transaction(conn, b.cookies[COOKIE]):
                with pytest.raises(SessionError) as error:
                    resolve_choice(conn, "chat")
                assert error.value.status == 409
            with reader_transaction(conn, a.cookies[COOKIE]):
                assert (
                    str(resolve_choice(conn, "chat").binding_id) == second["binding_id"]
                )
        rows = b.get(MODELS).json()["items"]
        assert len(rows) == 2
        assert [row for row in rows if row["personal_override"]] == [
            first | {"personal_override": True}
        ]
        page = b.get(MODELS + "?limit=1").json()
        assert (
            b.get(MODELS, params={"cursor": page["next_cursor"]}).json()["items"]
            == rows[1:]
        )
        write(b, PREF, {"purpose": "chat"}, 204)
        write(b, PREF, target, 204, preference)
        assert len(b.get(MODELS).json()["items"]) == 1
        assert a.get("/api/v1/books/" + book["book_id"]).json()["title"] == "private"

        for purpose in ["vision", "rerank", "embedding"]:
            data = CHAT | dict(alias=purpose, purpose=purpose)
            if purpose == "embedding":
                data["dimensions"] = 384
            catalog["data"] = [data]
            write(a, REGISTER, data, 409)
            catalog["data"][0] = data | dict(revision=1)
            chosen = write(a, REGISTER, data, 201)
            toggle(a, chosen)
            default = dict(purpose=purpose, binding_id=chosen["binding_id"])
            write(a, DEFAULT, default)
            write(b, PREF, default, 204)
        catalog["data"][0]["dimensions"] = 768
        write(b, PREF, default, 409)
        write(b, PREF, {"purpose": "embedding"}, 409)
        catalog["data"][0]["revision"] = 2
        new = data | dict(dimensions=768)
        write(a, REGISTER, new, 409)
        toggle(a, chosen, False)
        replacement = write(a, REGISTER, new, 201)
        toggle(a, replacement)
        for path in (DEFAULT, PREF):
            write(a, path, default | {"binding_id": replacement["binding_id"]}, 409)
        assert set(calls) == {("/catalog", "Bearer test-secret")}
