import os
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

import psycopg
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from oban.schema import install_sql
from sqlalchemy import URL, make_url

from afterread.modules.accounts.session import Reader, active_session, digest


def sqlalchemy_url(url: str) -> URL:
    return make_url(url).set(drivername="postgresql+psycopg")


def alembic_config() -> Config:
    default = Path(__file__).resolve().parents[3] / "alembic.ini"
    return Config(os.environ.get("ALEMBIC_CONFIG", default))


def migration_heads() -> set[str]:
    return set(ScriptDirectory.from_config(alembic_config()).get_heads())


def migrate() -> None:
    command.upgrade(alembic_config(), "head")
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"]) as conn:
        conn.execute(install_sql("oban"))
        conn.execute("GRANT SELECT ON public.alembic_version TO afterread_app")
        conn.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA oban "
            "TO afterread_app"
        )


@contextmanager
def reader_transaction(conn: psycopg.Connection, token: str):
    """Resolve a bearer inside a top-level transaction. Never inherit reader context."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise RuntimeError("reader_transaction requires an idle connection")
    with conn.transaction():
        yield bind_reader(conn, token)


def bind_reader(conn: psycopg.Connection, token: str, *, touch: bool = True) -> Reader | None:
    """Bind a verified token for the remainder of this transaction only."""
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.INTRANS:
        raise RuntimeError("bind_reader requires a transaction")
    conn.execute(
        "SELECT set_config('afterread.session_digest', %s, true)", (digest(token),)
    )
    row = conn.execute("SELECT * FROM session_info()").fetchone()
    if not row or not active_session(*row[2:]):
        return None
    reader = Reader(row[0], row[1], row[3])
    if not touch:
        # Security writes must acquire account locks before session locks.
        return reader
    conn.execute("""
        UPDATE login_sessions SET seen_at = now()
        WHERE reader_id = %s AND id = %s AND seen_at < now() - interval '1 minute'
    """, (reader.account_id, reader.session_id))
    return reader


class RequestMismatch(Exception):
    pass


def claim_request(conn: psycopg.Connection, operation: str, key: UUID,
                  fingerprint: str) -> UUID | None:
    """Return the prior result id or reserve this intent in the caller's transaction."""
    first = conn.execute("""
        INSERT INTO request_keys (reader_id, operation, request_key, fingerprint)
        VALUES (current_reader(), %s, %s, %s)
        ON CONFLICT DO NOTHING RETURNING true
    """, (operation, key, fingerprint)).fetchone()
    if first:
        return None
    row = conn.execute("""
        SELECT fingerprint, result_id FROM request_keys
        WHERE reader_id = current_reader() AND operation = %s AND request_key = %s
    """, (operation, key)).fetchone()
    if not row or row[0] != fingerprint or row[1] is None:
        raise RequestMismatch
    return row[1]


def finish_request(conn: psycopg.Connection, operation: str, key: UUID, result_id: UUID):
    conn.execute("""
        UPDATE request_keys SET result_id = %s
        WHERE reader_id = current_reader() AND operation = %s AND request_key = %s
    """, (result_id, operation, key))


if __name__ == "__main__":
    migrate()
