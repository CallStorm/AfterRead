import asyncio
from hashlib import sha256

import psycopg
from oban import worker

from afterread.adapters.s3 import (
    ObjectConflict,
    StorageUnavailable,
    put_immutable,
    read_object,
    storage,
)
from afterread.jobs.cleanup import cleanup
from afterread.modules.files.assets import thumbnail
from afterread.settings import database_url


def prepare(key, mime, size, digest):
    with storage() as client:
        data = read_object(client, key, size, digest)
    preview = thumbnail(data, mime)
    return preview, sha256(preview).hexdigest()


def run_batch(job):
    args = job.args
    with psycopg.connect(database_url(), autocommit=True) as conn:

        def batch(step, size=None, checksum=None):
            return conn.execute(
                "SELECT * FROM image_batch(%s,%s,%s,%s,%s,%s,%s)",
                (
                    args["reader_id"],
                    args["job_id"],
                    args["version"],
                    job.id,
                    step,
                    size,
                    checksum,
                ),
            ).fetchone()

        source = batch("start")
        if not source:
            return
        kind, key, mime, size, digest = source
        try:
            # Decode outside locks. A pause or deletion invalidates the final batch.
            if kind == "thumbnail":
                preview, checksum = prepare(key, mime, size, digest)
            with conn.transaction():
                if not batch("lock"):
                    return
                if kind == "cleanup":
                    cleanup(key)
                    batch("done")
                else:
                    with storage() as client:
                        put_immutable(
                            client, key + ".thumb", preview, "image/webp", checksum
                        )
                    batch("done", len(preview), checksum)
        except (StorageUnavailable, ObjectConflict, ValueError):
            batch("failed")


@worker(queue="default")
class ImageBatch:
    async def process(self, job):
        await asyncio.to_thread(run_batch, job)
