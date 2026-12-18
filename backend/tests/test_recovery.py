import os
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from alembic import command

from afterread.adapters.postgres import alembic_config, bind_reader, migrate
from afterread.cli.bootstrap import bootstrap
from afterread.modules.accounts.credentials import login_candidate, passwords, recovery_pair
from afterread.modules.accounts.recovery import credential_epoch
from afterread.settings import database_url
from test_members import together
from test_session import COOKIE, DEVICES, LOGIN, ORIGIN, PASSWORD, SESSION, browser, login, token

RECOVER = "/api/v1/recoveries"
CHANGE = "/api/v1/me/password"
ROTATE = "/api/v1/me/recovery-code"
NEW = "synthetic-only*new-moon"


def test_credential_epoch():
    assert credential_epoch(3, True) == 4
    try:
        credential_epoch(3, False)
    except PermissionError:
        pass
    else:
        raise AssertionError("未验证本人身份")


@pytest.fixture
def owner(postgres, monkeypatch):
    command.upgrade(alembic_config(), "0102")
    code = bootstrap("alice", "甲", PASSWORD)
    migrate()
    monkeypatch.setenv("AFTERREAD_ORIGIN", ORIGIN)
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"], autocommit=True) as db:
        yield db, code


def reset(code, name="alice"):
    return {"login_name": name, "recovery_code": code, "new_password": NEW}


def problem(response):
    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    del data["request_id"]
    return data


def check_private(db, logs, *secrets):
    for table in ("accounts", "login_sessions", "audit_events", "request_keys", "login_limits"):
        logs += str(db.execute(f"SELECT * FROM {table}").fetchall())
    assert all(value not in logs for value in secrets)


def test_concurrent_recovery_consumes_once_and_preserves_anonymous_session(owner, caplog):
    db, code = owner
    with browser() as a, browser() as b, browser() as left, browser() as right:
        account = login(a)["account"]
        login(b)
        h1, h2 = token(left), token(right)
        key = {"Idempotency-Key": str(uuid4())}
        ok, stale = together(
            lambda: left.post(RECOVER, json=reset(code, " Ａlice "), headers=h1 | key),
            lambda: right.post(RECOVER, json=reset(code), headers=h2 | key),
        )
        assert (ok.status_code, stale.status_code) == (200, 409)
        assert ok.headers["cache-control"] == "no-store" and "set-cookie" not in ok.headers
        assert set(ok.json()) == {"recovery_code"}
        fresh = ok.json()["recovery_code"]
        assert len(fresh) >= 22 and fresh != code
        assert token(left) == h1 and token(right) == h2
        assert a.get(DEVICES).status_code == b.get(DEVICES).status_code == 401
        assert left.get(DEVICES).status_code == right.get(DEVICES).status_code == 401
        replay = left.post(RECOVER, json=reset(code), headers=h1 | key)
        missing = left.post(RECOVER, json=reset(code, "unknown"), headers=h1)
        wrong = left.post(RECOVER, json=reset("wrong"), headers=h1)
        assert problem(stale) == problem(replay) == problem(missing) == problem(wrong)
        assert db.execute("SELECT count(*) FROM request_keys").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM login_sessions WHERE revoked_at IS NOT NULL").fetchone() == (2,)
        epoch, pwd, recovery = db.execute(
            "SELECT auth_epoch, password_hash, recovery_hash FROM accounts"
        ).fetchone()
        assert epoch == 2 and passwords.verify(NEW, pwd) and passwords.verify(fresh, recovery)
        assert left.post(SESSION, json=LOGIN, headers=h1).status_code == 401
        result = left.post(SESSION, json=LOGIN | {"password": NEW}, headers=h1)
        assert result.json()["account"] == account
        check_private(db, caplog.text + replay.text + stale.text + result.text, code, fresh, PASSWORD, NEW)


def test_recovery_requires_anonymous_csrf_and_throttles_across_names(owner):
    db, code = owner
    with browser() as a, browser() as guest:
        login(a)
        headers = token(guest)
        signed_in = a.post(RECOVER, json=reset(code), headers=token(a))
        missing_token = guest.post(RECOVER, json=reset(code))
        assert signed_in.status_code == missing_token.status_code == 403
        for extra in ({"reader_id": str(uuid4())}, {"new_password": " " * 16}, {"new_password": "short"}):
            invalid = guest.post(RECOVER, json=reset(code) | extra, headers=headers)
            assert invalid.status_code == 422
        db.execute("UPDATE accounts SET status = 'disabled'")
        denied = guest.post(RECOVER, json=reset(code), headers=headers)
        for index in range(4):
            response = guest.post(RECOVER, json=reset(code, f"name{index}"), headers=headers)
            assert problem(denied) == problem(response)
        db.execute("UPDATE accounts SET status = 'active'")
        blocked = guest.post(RECOVER, json=reset(code), headers=headers)
        assert blocked.status_code == 429 and blocked.headers["retry-after"] == "60"
        db.execute("UPDATE login_limits SET expires_at = now() - interval '1 second'")
        recovered = guest.post(RECOVER, json=reset(code), headers=headers)
        assert recovered.status_code == 200


def test_self_service_reauth_and_session_revocation(owner, caplog):
    db, code = owner
    with browser() as a, browser() as b, browser() as guest:
        account = login(a)["account"]
        login(b)
        headers, anonymous = token(a), token(guest)
        current = {"current_password": PASSWORD}
        for path, body in ((ROTATE, current), (CHANGE, current | {"new_password": NEW})):
            assert guest.post(path, json=body, headers=anonymous).status_code == 401
            assert a.post(path, json=body).status_code == 403
            assert a.post(path, json=body | {"reader_id": str(uuid4())}, headers=headers).status_code == 422
            bad = a.post(path, json=body | {"current_password": "wrong"}, headers=headers)
            assert bad.status_code == 409 and "recovery_code" not in bad.text
        assert passwords.verify(code, db.execute("SELECT recovery_hash FROM accounts").fetchone()[0])
        reused = a.post(CHANGE, json=current | {"new_password": PASSWORD}, headers=headers)
        assert reused.status_code == 422
        for _ in range(3):
            wrong = b.post(ROTATE, json={"current_password": "wrong"}, headers=token(b))
            assert wrong.status_code == 409
        limited = a.post(ROTATE, json=current, headers=headers)
        assert limited.status_code == 429 and limited.headers["retry-after"] == "60"
        db.execute("UPDATE login_limits SET expires_at = now() - interval '1 second'")
        response = a.post(ROTATE, json=current, headers=headers)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        fresh = response.json()["recovery_code"]
        assert fresh != code and passwords.verify(
            fresh, db.execute("SELECT recovery_hash FROM accounts").fetchone()[0]
        )
        assert a.get(DEVICES).status_code == b.get(DEVICES).status_code == 200
        obsolete = guest.post(RECOVER, json=reset(code), headers=anonymous)
        assert obsolete.status_code == 409
        changed = a.post(CHANGE, json=current | {"new_password": NEW}, headers=headers)
        assert changed.status_code == 204 and not changed.content and COOKIE not in a.cookies
        assert changed.headers["cache-control"] == "no-store"
        assert a.get(DEVICES).status_code == b.get(DEVICES).status_code == 401
        assert guest.post(SESSION, json=LOGIN, headers=anonymous).status_code == 401
        result = guest.post(SESSION, json=LOGIN | {"password": NEW}, headers=anonymous)
        assert result.json()["account"] == account
        epoch, recovery = db.execute("SELECT auth_epoch, recovery_hash FROM accounts").fetchone()
        assert epoch == 2 and passwords.verify(fresh, recovery)
        check_private(db, caplog.text + changed.text, code, fresh, PASSWORD, NEW)
        with psycopg.connect(database_url(), autocommit=True) as runtime:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                runtime.execute("SELECT password_hash, recovery_hash FROM accounts")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                runtime.execute("UPDATE accounts SET recovery_hash = 'invalid'")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                runtime.execute("SELECT replace_credentials(NULL, 'invalid', NULL, 'changePassword')")


def test_revocation_during_reauthentication_blocks_write(owner):
    db, original = owner
    with browser() as client, psycopg.connect(database_url(), autocommit=True) as app:
        login(client)
        with app.transaction(), ThreadPoolExecutor(1) as pool:
            reader = bind_reader(app, client.cookies[COOKIE], touch=False)
            salt = app.execute("SELECT reauth_salt()").fetchone()[0]
            candidate = login_candidate(PASSWORD, salt)
            _, replacement = recovery_pair()
            with db.transaction():
                db.execute("SELECT id FROM accounts WHERE id = %s FOR UPDATE", (reader.account_id,))
                pending = pool.submit(app.execute, "SELECT * FROM change_credential(%s, NULL, %s)",
                                      (candidate, replacement))
                deadline = time.monotonic() + 5
                while not db.execute(
                    "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", (app.info.backend_pid,)
                ).fetchone()[0]:
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
                db.execute("UPDATE login_sessions SET revoked_at = clock_timestamp()")
            assert pending.result(timeout=5).fetchone() is None
        assert passwords.verify(original, db.execute("SELECT recovery_hash FROM accounts").fetchone()[0])


def test_recovery_rolls_back_if_audit_fails(owner):
    db, code = owner
    with browser() as client, browser() as guest:
        login(client)
        headers = token(guest)
        unchanged = reset(code) | {"new_password": PASSWORD}
        reused = guest.post(RECOVER, json=unchanged, headers=headers)
        assert reused.status_code == 409
        db.execute("""
            ALTER TABLE audit_events ADD CONSTRAINT fail_recovery
            CHECK (operation <> 'recoverAccount' OR outcome <> 'success')
        """)
        failed = guest.post(RECOVER, json=reset(code), headers=headers)
        assert failed.status_code == 500
        assert client.get(DEVICES).status_code == 200
        epoch, pwd, recovery = db.execute("SELECT auth_epoch, password_hash, recovery_hash FROM accounts").fetchone()
        assert epoch == 1 and passwords.verify(PASSWORD, pwd) and passwords.verify(code, recovery)
        db.execute("ALTER TABLE audit_events DROP CONSTRAINT fail_recovery")
        retried = guest.post(RECOVER, json=reset(code), headers=headers)
        assert retried.status_code == 200 and client.get(DEVICES).status_code == 401
