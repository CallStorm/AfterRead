import asyncio
import logging
import signal
import sys

import psycopg

from afterread.jobs.dispatch import open_oban
from afterread.jobs.expire_runs import expire_runs
from afterread.jobs.purge_diagnostics import purge_diagnostics
from afterread.settings import database_url
from afterread.jobs.rebuild import clean_indexes


async def expire_uploads(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            async with await psycopg.AsyncConnection.connect(
                database_url(), connect_timeout=5
            ) as conn:
                await conn.execute("SELECT expire_uploads()")
        except psycopg.Error:
            # Do not log the database exception, which may contain private values.
            logging.warning("Upload expiry deferred")
        try:
            await asyncio.wait_for(stop.wait(), timeout=600)
        except TimeoutError:
            continue


async def main() -> None:
    stop = asyncio.Event()
    if sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)

    async with open_oban(consume=True):
        await asyncio.gather(
            expire_uploads(stop),
            expire_runs(stop),
            purge_diagnostics(stop),
            clean_indexes(stop),
        )


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
