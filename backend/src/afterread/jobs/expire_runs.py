import asyncio
import logging

import psycopg
from afterread.settings import database_url


async def expire_runs(stop):
    while not stop.is_set():
        try:
            async with await psycopg.AsyncConnection.connect(
                database_url(), connect_timeout=5
            ) as conn:
                await conn.execute("SELECT expire_ai_runs()")
        except psycopg.Error:
            logging.warning("Stream expiry deferred")
        try:
            await asyncio.wait_for(stop.wait(), timeout=30)
        except TimeoutError:
            continue
