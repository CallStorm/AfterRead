import os
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from fastapi.testclient import TestClient

from afterread.adapters.postgres import alembic_config, migrate
from afterread.api.main import create_app
from afterread.modules.accounts.session import active_session
from afterread.settings import database_url

ORIGIN = "https://books.example"
COOKIE = "__Host-afterread"
SESSION = "/api/v1/session"
DEVICES = "/api/v1/me/sessions"
PASSWORD = "synthetic-only*correct-sun"
LOGIN = {"login_name": "alice", "password": PASSWORD}


def test_active_session():
    assert active_session(True, 2, 2, False, 10)
    assert not active_session(True, 3, 2, False, 10)
    assert not active_session(True, 2, 2, False, 0)
    assert not active_session(False, 2, 2, False, 10)
    assert not active_session(True, 2, 2, True, 10)


@pytest.fixture
def identity(postgres, monkeypatch):
    from afterread.cli.bootstrap import bootstrap

    command.upgrade(alembic_config(), "0000")
    migrate()
    monkeypatch.setenv("AFTERREAD_ORIGIN", ORIGIN)
    code = bootstrap("alice", "甲", PASSWORD)
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"], autocommit=True) as db:
        yield db, code


def browser():
    return TestClient(create_app(), base_url=ORIGIN, headers={"Origin": ORIGIN})


def token(client):
    response = client.get(SESSION)
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def login(client, name="alice"):
    response = client.post(SESSION, json={**LOGIN, "login_name": name}, headers=token(client))
    assert response.status_code == 200, response.text
    return response.json()


def test_bootstrap_is_one_time_and_hashes_both_credentials(identity):
    from pwdlib import PasswordHash
    from afterread.cli.bootstrap import bootstrap

    db, code = identity
    role, status, password_hash, recovery_hash = db.execute(
        "SELECT role,status,password_hash,recovery_hash FROM accounts"
    ).fetchone()
    assert (role, status) == ("admin", "active")
    assert len(code) >= 22
    for value, encoded in [(PASSWORD, password_hash), (code, recovery_hash)]:
        assert encoded.startswith("$argon2id$")
        assert PasswordHash.recommended().verify(value, encoded)
    with pytest.raises(RuntimeError):
        bootstrap("second", "乙", PASSWORD)
    assert db.execute("SELECT count(*) FROM accounts").fetchone() == (1,)
    assert db.execute("SELECT operation, outcome FROM audit_events").fetchall() == [
        ("bootstrap", "success")
    ]


def test_origin_cookie_csrf_and_epoch(identity, monkeypatch, caplog):
    db, code = identity
    with browser() as client:
        assert client.get(DEVICES).status_code == 401
        response = client.get(SESSION)
        assert set(response.json()) == {"csrf_token"}
        anon = client.cookies[COOKIE]
        headers = token(client)
        assert client.cookies[COOKIE] == anon
        for more in [{}, {"X-CSRF-Token": "bogus"}, {**headers, "Origin": "null"},
                     {**headers, "Origin": "https://other.example"},
                     {**headers, "Host": "other.example"}]:
            assert client.post(SESSION, headers=more, json=LOGIN).status_code == 403
        client.headers.pop("origin")
        assert client.post(SESSION, headers=headers, json=LOGIN).status_code == 403
        client.headers["origin"] = ORIGIN
        invalid = client.post(SESSION, headers=headers, json={**LOGIN, "reader_id": code})
        assert invalid.status_code == 422
        assert PASSWORD not in invalid.text + caplog.text
        assert code not in invalid.text + caplog.text
        response = client.post(SESSION, headers=headers, json=LOGIN)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        cookie = response.headers["set-cookie"].lower()
        assert all(s in cookie for s in ["httponly", "secure", "samesite=strict", "path=/"])
        assert "domain=" not in cookie
        value = client.cookies[COOKIE]
        assert value != anon
        assert headers != token(client)
        assert client.get(SESSION).json() == response.json()
        assert response.json()["account"]["display_name"] == "甲"
        assert client.delete(SESSION, headers=headers).status_code == 403
        assert client.delete(SESSION).status_code == 403
        assert value not in str(db.execute("SELECT * FROM login_sessions").fetchall())
        db.execute("UPDATE accounts SET auth_epoch = auth_epoch + 1")
        assert client.get(DEVICES).status_code == 401
        assert set(client.get(SESSION).json()) == {"csrf_token"}
    monkeypatch.delenv("AFTERREAD_ORIGIN")
    assert browser().get(SESSION).status_code == 403
    monkeypatch.setenv("AFTERREAD_ORIGIN", "http://books.example")
    assert TestClient(create_app(), base_url="http://books.example").get(SESSION).status_code == 403


def test_login_failure_is_generic_and_throttled(identity, caplog):
    db, code = identity
    with browser() as client:
        headers = token(client)
        for name in ["alice", "unknown"]:
            for _ in range(5):
                response = client.post(SESSION, headers=headers, json={
                    "login_name": name, "password": code
                })
                assert response.status_code == 401
                assert response.json()["code"] == "INVALID_CREDENTIALS"
                assert name not in response.text
            limited = client.post(SESSION, headers=headers, json={**LOGIN, "login_name": name})
            assert limited.status_code == 429
            assert limited.headers["retry-after"]
        assert code not in caplog.text + str(db.execute("SELECT * FROM audit_events").fetchall())
        assert db.execute("SELECT count(*) FROM login_sessions").fetchone() == (0,)


def test_devices_revocation_idempotency_logout_and_rls(identity):
    from afterread.adapters.postgres import reader_transaction

    db, _ = identity
    db.execute("""
        INSERT INTO accounts(id, login_name, display_name, role, status, password_hash,
                             recovery_hash, auth_epoch, projection_seq, timezone)
        SELECT gen_random_uuid(), 'bob', '乙', 'reader', 'active', password_hash,
               recovery_hash, 1, 0, timezone FROM accounts
    """)
    with browser() as a, browser() as b, browser() as other:
        alice = UUID(login(a)["account"]["account_id"])
        login(other)
        bob = UUID(login(b, "bob")["account"]["account_id"])
        cookies = [c.cookies[COOKIE] for c in (a, b)]
        with psycopg.connect(database_url(), autocommit=True) as conn:
            for table in ["accounts", "login_sessions", "audit_events", "request_keys"]:
                assert conn.execute(
                    "SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname=%s",
                    (table,),
                ).fetchone() == (True,)
            for statement in [
                "SELECT password_hash FROM accounts",
                "SELECT token_digest FROM login_sessions",
                "UPDATE accounts SET role='admin'",
                "INSERT INTO login_sessions DEFAULT VALUES",
                "SELECT * FROM audit_events",
            ]:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)
            for raw, owner, count in [(cookies[0], alice, 2), (cookies[1], bob, 1)]:
                with reader_transaction(conn, raw) as current:
                    assert current.account_id == owner
                    assert conn.execute("SELECT reader_id FROM login_sessions").fetchall() == [
                        (owner,)
                    ] * count
                    assert conn.execute("SELECT id FROM accounts").fetchall() == [(owner,)]
                conn.execute("SELECT set_config('afterread.reader_id', %s, false)", (str(owner),))
                assert conn.execute("SELECT reader_id FROM login_sessions").fetchall() == []
                assert conn.execute("SELECT id FROM accounts").fetchall() == []

        page = a.get(DEVICES + "?limit=1").json()
        assert len(page["items"]) == 1
        assert len(a.get(DEVICES, params={"cursor": page["next_cursor"]}).json()["items"]) == 1
        assert b.get(DEVICES, params={"cursor": page["next_cursor"]}).status_code == 422
        rows = a.get(DEVICES).json()["items"]
        assert len(rows) == 2 and sum(d["current"] for d in rows) == 1
        target = DEVICES + "/" + next(d["session_id"] for d in rows if not d["current"])
        own = DEVICES + "/" + next(d["session_id"] for d in rows if d["current"])
        headers = {**token(a), "Idempotency-Key": str(uuid4())}
        assert b.delete(target, headers={**headers, **token(b)}).status_code == 404
        assert a.delete(target, headers=token(a)).status_code == 422
        assert a.delete(target, headers=headers).status_code == 204
        assert a.delete(target, headers=headers).status_code == 204
        assert a.delete(own, headers=headers).status_code == 409
        assert other.get(DEVICES).status_code == 401
        assert len(a.get(DEVICES).json()["items"]) == 1
        assert a.delete(SESSION, headers=token(a)).status_code == 204
        assert COOKIE not in a.cookies
        assert a.get(DEVICES, headers={"Cookie": f"{COOKIE}={cookies[0]}"}).status_code == 401
        assert b.get(DEVICES).status_code == 200
        db.execute("UPDATE accounts SET status = 'disabled' WHERE id = %s", (bob,))
        assert b.get(DEVICES).status_code == 401
        assert db.execute("SELECT count(*) FROM request_keys").fetchone() == (1,)


def test_expired_and_replayed_credentials_and_unexpected_inputs(identity):
    db, _ = identity
    with browser() as client, browser() as replay:
        headers = token(client)
        old = client.cookies[COOKIE]
        login(client)
        replay.headers["Cookie"] = f"{COOKIE}={old}"
        assert replay.post(SESSION, json=LOGIN, headers=headers).status_code == 403
        assert client.request("DELETE", SESSION, headers=token(client),
                              json={"reader_id": str(uuid4())}).status_code == 422
        assert client.delete(SESSION + "?other=value", headers=token(client)).status_code == 422
        db.execute("""
            UPDATE login_sessions SET created_at = now() - interval '2 days',
                                      expires_at = now() - interval '1 day'
        """)
        assert client.get(DEVICES).status_code == 401
        assert client.delete(SESSION, headers={"X-CSRF-Token": "wrong"}).status_code == 403
        assert set(client.get(SESSION).json()) == {"csrf_token"}
        headers = token(client)
        db.execute("UPDATE anonymous_sessions SET expires_at = now() - interval '1 hour'")
        assert client.post(SESSION, headers=headers, json=LOGIN).status_code == 403


def test_bootstrap_rejects_invalid_input(monkeypatch):
    from afterread.cli.bootstrap import bootstrap
    from afterread.modules.accounts.credentials import hash_password

    monkeypatch.delenv("AFTERREAD_MIGRATION_URL", raising=False)
    with pytest.raises(ValueError):
        hash_password("short")
    with pytest.raises(ValueError):
        bootstrap("  ", "甲", PASSWORD)
    with pytest.raises(ValueError):
        bootstrap("alice", "  ", PASSWORD)
