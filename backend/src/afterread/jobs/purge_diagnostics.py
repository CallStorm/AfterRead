import asyncio
import logging

import psycopg
from afterread.settings import database_url


async def purge_diagnostics(stop):
    while not stop.is_set():
        try:
            async with await psycopg.AsyncConnection.connect(
                database_url(), connect_timeout=5
            ) as conn:
                await conn.execute("SELECT purge_diagnostics()")
        except psycopg.Error:
            logging.warning("Diagnostic cleanup deferred")
        try:
            await asyncio.wait_for(stop.wait(), timeout=3600)
        except TimeoutError:
            continue
