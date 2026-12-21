import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from oban import Job, Oban
from sqlalchemy.ext.asyncio import AsyncConnection

from afterread.settings import database_url


@asynccontextmanager
async def open_oban(*, consume: bool = False) -> AsyncIterator[Oban]:
    if os.getenv("AFTERREAD_DISPATCH_MODE", "transaction") != "transaction":
        raise ValueError("Only transaction dispatch is supported")

    pool = await Oban.create_pool(database_url())
    try:
        queues = {"default": 1} if consume else None
        async with Oban(pool=pool, prefix="oban", queues=queues) as oban:
            yield oban
    finally:
        await pool.close()


async def enqueue(oban: Oban, conn: AsyncConnection, job: Job) -> Job:
    if not conn.in_transaction():
        raise ValueError("Enqueue requires an active business transaction")
    # SQLAlchemy tracks a logical transaction even in driver autocommit mode.
    raw = await conn.get_raw_connection()
    if raw.driver_connection.autocommit:
        raise ValueError("Enqueue cannot use an autocommit connection")
    return await oban.enqueue(job, conn=conn)


def deliver(conn, reader_id, job_id, version, *, recognition=False, rebuild=False):
    # The API uses synchronous psycopg. Insert the Oban job on that exact
    # connection, never on an independent async pool transaction.
    from psycopg.pq import TransactionStatus
    from psycopg.types.json import Jsonb
    from afterread.jobs.thumbnails import ImageBatch
    from afterread.jobs.recognize import Recognize
    from afterread.jobs.rebuild import Rebuild

    if conn.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("Enqueue requires an active business transaction")
    job = (Rebuild if rebuild else Recognize if recognition else ImageBatch).new(
        {"reader_id": str(reader_id), "job_id": str(job_id), "version": version}
    )
    conn.execute(
        "INSERT INTO oban.oban_jobs(worker,queue,args) VALUES(%s,%s,%s)",
        (job.worker, job.queue, Jsonb(job.args)),
    )


def schedule(conn, reader_id, source_id, kind):
    if os.getenv("AFTERREAD_DISPATCH_MODE", "transaction") != "transaction":
        raise ValueError("Only transaction dispatch is supported")
    row = conn.execute(
        """
        INSERT INTO jobs(reader_id,kind,source_id,source_epoch,dedup_key)
        SELECT reader_id,%s,id,auth_epoch,%s || ':' || id || ':' || auth_epoch
        FROM sources WHERE reader_id=%s AND id=%s AND asset_id IS NOT NULL
        AND NOT EXISTS (SELECT FROM assets t WHERE t.reader_id=sources.reader_id
            AND t.parent_id=sources.asset_id AND t.state='ready')
        ON CONFLICT(reader_id,dedup_key) DO NOTHING RETURNING id,version
    """,
        (kind, kind, reader_id, source_id),
    ).fetchone()
    if row:
        deliver(conn, reader_id, *row)
