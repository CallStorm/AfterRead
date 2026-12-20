import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from oban import worker
from sqlalchemy.ext.asyncio import create_async_engine

from afterread.adapters.postgres import migrate, migration_heads, sqlalchemy_url
from afterread.api.main import create_app
from afterread.jobs.dispatch import enqueue, open_oban
from afterread.settings import database_url


def test_only_current_migrations_are_ready(postgres):
    with TestClient(create_app()) as client:
        assert client.get("/health/ready").status_code == 503
        migrate()
        migrate()
        assert client.get("/health/ready").status_code == 200
        with psycopg.connect(database_url(), autocommit=True) as app:
            assert app.execute("SELECT version_num FROM alembic_version").fetchall() == [
                (next(iter(migration_heads())),)
            ]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute("CREATE TABLE public.unauthorized (id int)")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute("DELETE FROM alembic_version")

        with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"], autocommit=True) as db:
            db.execute("ALTER TABLE oban.oban_jobs RENAME TO unavailable")
            assert client.get("/health/ready").status_code == 503
            db.execute("ALTER TABLE oban.unavailable RENAME TO oban_jobs")
            db.execute("UPDATE alembic_version SET version_num = 'unexpected'")
            assert client.get("/health/ready").status_code == 503
            db.execute("DELETE FROM alembic_version")
            assert client.get("/health/ready").status_code == 503


@worker(queue="default")
class ProcessMarker:
    async def process(self, job):
        async with await psycopg.AsyncConnection.connect(database_url()) as conn:
            await conn.execute(
                "UPDATE markers SET processed = processed + 1 WHERE id = %s",
                (job.args["id"],),
            )


def run_worker_until_completed(observer, job_id, *, attempt=1):
    # A separate interpreter must find the test worker by its module name.
    with subprocess.Popen(
        [sys.executable, "-m", "afterread.jobs.worker"], cwd=Path(__file__).parent
    ) as process:
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                assert process.poll() is None
                row = observer.execute(
                    "SELECT state, attempt FROM oban.oban_jobs WHERE id = %s", (job_id,)
                ).fetchone()
                if row == ("completed", attempt):
                    return
                time.sleep(0.1)
            pytest.fail(f"Worker did not complete job {job_id}: {row}")
        finally:
            process.terminate()


COUNTS = "SELECT (SELECT count(*) FROM markers), (SELECT count(*) FROM oban.oban_jobs)"


async def write_marker(marker_id, observer, *, rollback=False):
    engine = create_async_engine(sqlalchemy_url(database_url()))
    try:
        async with open_oban() as oban, engine.begin() as conn:
            await conn.exec_driver_sql("INSERT INTO markers(id) VALUES (%s)", (marker_id,))
            job = await enqueue(oban, conn, ProcessMarker.new({"id": marker_id}))
            if rollback:
                assert (await conn.exec_driver_sql(COUNTS)).one() == (1, 1)
                assert observer.execute(COUNTS).fetchone() == (0, 0)
                raise RuntimeError("injected before commit")
            return job.id
    finally:
        await engine.dispose()


def test_transaction_rollback_commit_and_worker_restart(postgres, monkeypatch):
    migrate()
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"]) as db:
        db.execute("CREATE TABLE markers (id int PRIMARY KEY, processed int DEFAULT 0)")
        db.execute("GRANT SELECT, INSERT, UPDATE ON markers TO afterread_app")
    monkeypatch.delenv("AFTERREAD_MIGRATION_URL")

    with psycopg.connect(database_url(), autocommit=True) as observer:
        def submit(marker_id, **kwargs):
            return asyncio.run(
                write_marker(marker_id, observer, **kwargs),
                loop_factory=asyncio.SelectorEventLoop,
            )

        with pytest.raises(RuntimeError, match="injected before commit"):
            submit(1, rollback=True)
        assert observer.execute(COUNTS).fetchone() == (0, 0)

        job_id = submit(2)
        assert observer.execute(COUNTS).fetchone() == (1, 1)
        run_worker_until_completed(observer, job_id)
        # A second job proves the restarted worker is consuming the same queue.
        run_worker_until_completed(observer, submit(3))
        assert observer.execute("SELECT * FROM markers ORDER BY id").fetchall() == [
            (2, 1), (3, 1)
        ]
        assert observer.execute(
            "SELECT state, attempt FROM oban.oban_jobs ORDER BY id"
        ).fetchall() == [("completed", 1), ("completed", 1)]


def test_enqueue_rejects_autocommit_inside_sqlalchemy_transaction(postgres):
    migrate()

    async def submit():
        engine = create_async_engine(
            sqlalchemy_url(database_url()), isolation_level="AUTOCOMMIT"
        )
        try:
            async with open_oban() as oban, engine.begin() as conn:
                assert conn.in_transaction()
                with pytest.raises(ValueError, match="autocommit"):
                    await enqueue(oban, conn, ProcessMarker.new({"id": 1}))
        finally:
            await engine.dispose()

    asyncio.run(submit(), loop_factory=asyncio.SelectorEventLoop)
    with psycopg.connect(database_url()) as observer:
        assert observer.execute("SELECT count(*) FROM oban.oban_jobs").fetchone() == (0,)
