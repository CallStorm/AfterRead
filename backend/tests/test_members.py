import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from pwdlib import PasswordHash

from afterread.adapters.postgres import alembic_config, migrate, reader_transaction
from afterread.cli.bootstrap import bootstrap
from afterread.modules.accounts.members import can_disable
from afterread.settings import database_url
from test_session import COOKIE, DEVICES, LOGIN, ORIGIN, PASSWORD, SESSION, browser, login, token

MEMBERS = "/api/v1/admin/members"
INVITES = "/api/v1/admin/invitations"
ACTIVATE = "/api/v1/activations"


def test_can_disable():
    assert not can_disable(True, 1)
    assert can_disable(True, 2)
    assert can_disable(False, 1)


@pytest.fixture
def admin(postgres, monkeypatch):
    command.upgrade(alembic_config(), "0101")
    bootstrap("alice", "甲", PASSWORD)
    migrate()
    monkeypatch.setenv("AFTERREAD_ORIGIN", ORIGIN)
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"], autocommit=True) as db, browser() as a:
        login(a)
        yield a, db


def invite(a, name="bob", status=201):
    response = a.post(INVITES, json={"login_name": name}, headers=token(a))
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def activation(invitation):
    return {"invitation_token": invitation["invitation_token"], "password": PASSWORD,
            "display_name": "乙", "timezone": "Asia/Shanghai"}


def keyed(client):
    return {**token(client), "Idempotency-Key": str(uuid4())}


def manage(a, target, action, headers=None):
    return a.post(f"{MEMBERS}/{target}/actions", json={"action": action},
                  headers=headers if headers is not None else keyed(a))


def together(left, right):
    barrier = Barrier(2, timeout=10)

    def run(fn):
        barrier.wait()
        return fn()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted(pool.map(run, [left, right]), key=lambda r: r.status_code)


def test_invitation_lifetime_and_reissue(admin, caplog):
    a, db = admin
    with browser() as guest:
        assert guest.get(MEMBERS).status_code == 401
        assert a.post(INVITES, json=LOGIN, headers=token(a)).status_code == 422
        first = invite(a, " Bob ")
        invite(a, "ＢＯＢ", 409)
        member_id = first["account_id"]
        assert manage(a, member_id, "enable").status_code == 409
        members = a.get(MEMBERS).json()["items"]
        assert {"account_id": member_id, "login_name": "bob", "role": "reader", "status": "invited",
                "invitation_id": first["invitation_id"],
                "invitation_expires_at": first["expires_at"]} in members
        assert first["invitation_token"] not in str(db.execute("SELECT * FROM invitations").fetchall())
        assert a.post(ACTIVATE, json=activation(first), headers=token(a)).status_code == 403
        path = INVITES + "/" + first["invitation_id"]
        assert a.delete(path, headers=token(a)).status_code == 422
        headers = keyed(a)
        assert a.delete(path, headers=headers).status_code == 204
        assert a.delete(path, headers=headers).status_code == 204
        assert "invitation_id" not in a.get(MEMBERS).text
        second = invite(a)
        assert second["account_id"] == member_id
        assert a.delete(INVITES + "/" + second["invitation_id"], headers=headers).status_code == 409
        db.execute("""
            UPDATE invitations SET issued_at = now() - interval '2 days',
                                   expires_at = now() - interval '1 day' WHERE revoked_at IS NULL
        """)
        assert "invitation_id" not in a.get(MEMBERS).text
        for stale in (first, second):
            assert guest.post(ACTIVATE, json=activation(stale), headers=token(guest)).status_code == 409
        third = invite(a)
        assert third["account_id"] == member_id
        assert third["invitation_token"] != second["invitation_token"]
        assert guest.post(ACTIVATE, json=activation(third)).status_code == 403
        for invalid in [{"display_name": " "}, {"password": "short"}, {"timezone": "../bad"},
                        {"login_name": "alice"}]:
            assert guest.post(ACTIVATE, json=activation(third) | invalid,
                              headers=token(guest)).status_code == 422
        assert guest.post(ACTIVATE, json=activation(third), headers=token(guest)).status_code == 200
        audit = str(db.execute("SELECT * FROM audit_events").fetchall())
        for item in (first, second, third):
            assert item["invitation_token"] not in caplog.text + audit + str(members)


def test_one_activation_two_connections_and_private_devices(admin, caplog):
    a, db = admin
    invitation = invite(a)
    with browser() as b, browser() as other:
        h1, h2 = token(b), token(other)
        ok, replay = together(
            lambda: b.post(ACTIVATE, json=activation(invitation), headers=h1),
            lambda: other.post(ACTIVATE, json=activation(invitation), headers=h2),
        )
        assert (ok.status_code, replay.status_code) == (200, 409)
        assert ok.headers["cache-control"] == "no-store"
        code = ok.json()["recovery_code"]
        assert len(code) >= 22 and code not in caplog.text + replay.text
        hashes = db.execute("""
            SELECT password_hash, recovery_hash FROM accounts JOIN invitations
            ON reader_id = accounts.id WHERE used_at IS NOT NULL AND status = 'active'
        """).fetchall()
        assert len(hashes) == 1
        for value, encoded in zip([PASSWORD, code], hashes[0], strict=True):
            assert PasswordHash.recommended().verify(value, encoded)
        assert a.delete(INVITES + "/" + invitation["invitation_id"], headers=keyed(a)).status_code == 409
        assert b.get(DEVICES).status_code == other.get(DEVICES).status_code == 401
        assert b.post(ACTIVATE, json=activation(invitation), headers=h1).status_code == 409
        member = login(b, "bob")["account"]
        assert member["display_name"] == "乙" and member["timezone"] == "Asia/Shanghai"
        invite(a, "bob", 409)
        assert b.get(MEMBERS).status_code == 403
        invite(b, "third", 403)
        assert b.delete(INVITES + "/" + invitation["invitation_id"], headers=keyed(b)).status_code == 403
        assert manage(b, member["account_id"], "disable").status_code == 403
        assert a.get(DEVICES).json()["items"][0]["session_id"] != b.get(DEVICES).json()["items"][0]["session_id"]
        page = a.get(MEMBERS + "?limit=1").json()
        rest = a.get(MEMBERS, params={"cursor": page["next_cursor"]}).json()
        assert len(page["items"]) == len(rest["items"]) == 1
        assert page["items"] != rest["items"]
        assert all(set(row) == {"account_id", "login_name", "role", "status"}
                   for row in page["items"] + rest["items"])
        with psycopg.connect(database_url(), autocommit=True) as conn:
            assert conn.execute("""
                SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname='invitations'
            """).fetchone() == (True,)
            with reader_transaction(conn, a.cookies[COOKIE]) as reader:
                assert conn.execute("SELECT reader_id FROM login_sessions").fetchall() == [(reader.account_id,)]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT token_digest FROM invitations")
            with reader_transaction(conn, b.cookies[COOKIE]):
                assert conn.execute("SELECT * FROM member_directory()").fetchall() == []


def test_admin_actions_fence_old_work_and_require_fresh_login(admin):
    a, db = admin
    with browser() as b, browser() as second:
        invitation = invite(a)
        member = invitation["account_id"]
        assert b.post(ACTIVATE, json=activation(invitation), headers=token(b)).status_code == 200
        login(b, "bob")
        login(second, "bob")
        with psycopg.connect(database_url(), autocommit=True) as conn:
            with reader_transaction(conn, b.cookies[COOKIE]) as old:
                assert manage(a, member, "disable", token(a)).status_code == 422
                headers = keyed(a)
                for _ in range(2):
                    response = manage(a, member, "disable", headers)
                    assert response.status_code == 200 and response.json()["status"] == "disabled"
                assert manage(a, member, "enable", headers).status_code == 409
                assert manage(a, uuid4(), "disable", headers).status_code == 409
                assert conn.execute("SELECT current_reader()").fetchone() == (None,)
                assert conn.execute("UPDATE login_sessions SET seen_at=now()").rowcount == 0
        assert db.execute("SELECT auth_epoch FROM accounts WHERE id=%s", (member,)).fetchone() == (old.epoch + 1,)
        assert db.execute("""
            SELECT count(*) FROM login_sessions WHERE reader_id=%s AND revoked_at IS NOT NULL
        """, (member,)).fetchone() == (2,)
        invite(a, "bob", 409)
        with browser() as guest:
            assert guest.post(SESSION, headers=token(guest), json=LOGIN | {"login_name": "bob"}).status_code == 401
        assert manage(a, member, "enable").json()["status"] == "active"
        for client in (b, second):
            assert client.get(DEVICES).status_code == 401
            login(client, "bob")
        assert manage(a, member, "revoke_sessions").json()["status"] == "active"
        assert b.get(DEVICES).status_code == second.get(DEVICES).status_code == 401
        assert manage(a, member, "disable", headers).json()["status"] == "active"


def test_simultaneous_self_disable_keeps_one_admin(admin):
    a, db = admin
    with browser() as b:
        invitation = invite(a)
        assert b.post(ACTIVATE, json=activation(invitation), headers=token(b)).status_code == 200
        db.execute("UPDATE accounts SET role='admin' WHERE login_name='bob'")
        alice = a.get(SESSION).json()["account"]["account_id"]
        bob = login(b, "bob")["account"]["account_id"]
        h1, h2 = keyed(a), keyed(b)
        ok, conflict = together(lambda: manage(a, alice, "disable", h1),
                                lambda: manage(b, bob, "disable", h2))
        assert (ok.status_code, conflict.status_code) == (200, 409)
        assert db.execute("SELECT count(*) FROM accounts WHERE role='admin' AND status='active'").fetchone() == (1,)
        assert sorted(c.get(MEMBERS).status_code for c in [a, b]) == [200, 401]


def test_invalid_activation_is_rate_limited(admin):
    with browser() as b:
        h = token(b)
        for index in range(6):
            response = b.post(ACTIVATE, headers=h, json=activation({"invitation_token": str(index)}))
            assert response.status_code == (429 if index == 5 else 409)
        assert response.headers["retry-after"]


def test_expiry_while_admin_waits_for_lock_prevents_write(admin):
    a, db = admin
    with psycopg.connect(database_url(), autocommit=True) as app, ThreadPoolExecutor(1) as pool:
        with reader_transaction(app, a.cookies[COOKIE]) as reader:
            with db.transaction():
                db.execute("SELECT id FROM accounts WHERE id = %s FOR UPDATE", (reader.account_id,))
                pending = pool.submit(app.execute, "SELECT lock_admin()")
                deadline = time.monotonic() + 5
                while not db.execute(
                    "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", (app.info.backend_pid,)
                ).fetchone()[0]:
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
                db.execute("UPDATE login_sessions SET expires_at = clock_timestamp()")
            assert pending.result(timeout=5).fetchone() == (None,)
