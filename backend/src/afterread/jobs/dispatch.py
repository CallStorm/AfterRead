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
