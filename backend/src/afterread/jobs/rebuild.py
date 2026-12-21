import asyncio
import logging
import os
import re
from psycopg.types.json import Jsonb
import json
import math
from http.client import HTTPConnection, HTTPSConnection

import psycopg
from oban import worker

from afterread.adapters import litellm
from afterread.adapters.qdrant import Collection, request
from afterread.modules.search.projection import can_switch
from afterread.settings import database_url


def verify(model):
    if litellm.resolve(model["alias"], "embedding", model["dimensions"]) != (
        "embedding",
        model["recipient"],
        model["revision"],
    ):
        raise ValueError("binding changed")


def embed(model, inputs):
    url = litellm.endpoint()
    transport = HTTPSConnection if url.scheme == "https" else HTTPConnection
    conn = transport(url.hostname, url.port, timeout=30)
    try:
        conn.request(
            "POST",
            url.path.rsplit("/", 1)[0] + "/embeddings",
            json.dumps({"model": model["alias"], "input": inputs}),
            {"Content-Type": "application/json", **litellm.auth_headers()},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("embedding rejected")
        rows = sorted(
            json.loads(response.read(8_388_608))["data"], key=lambda r: r["index"]
        )
        if [r["index"] for r in rows] != list(range(len(inputs))):
            raise ValueError("incomplete embeddings")
        vectors = [r["embedding"] for r in rows]
        for v in vectors:
            if (
                not isinstance(v, list)
                or len(v) != model["dimensions"]
                or not any(v)
                or not all(type(x) in (int, float) and math.isfinite(x) for x in v)
            ):
                raise ValueError("invalid embedding")
        return vectors
    finally:
        conn.close()


def execute(job):
    args = job.args
    with psycopg.connect(database_url(), autocommit=True) as conn:

        def step(stage="read", seq=-1):
            return conn.execute(
                "SELECT rebuild_step(%s,%s,%s,%s,%s,%s)",
                (
                    args["reader_id"],
                    args["job_id"],
                    args["version"],
                    job.id,
                    stage,
                    seq,
                ),
            ).fetchone()[0]

        snapshot = step()
        if not snapshot:
            return
        index = Collection(snapshot["id"])
        try:
            index.ensure(snapshot["dimensions"])
            # Durable point stamps are the checkpoint. Restarting never needs to
            # embed a batch that is already present with the same grants.
            existing = index.inventory()
            while snapshot and not snapshot.get("done"):
                rows = snapshot["rows"]
                stamps = {r["id"]: r["stamp"] for r in rows}
                index.remove(existing.keys() - stamps.keys())
                existing = {k: v for k, v in existing.items() if k in stamps}
                batch = [r for r in rows if existing.get(r["id"]) != r["stamp"]][:16]
                if batch:
                    dense = [r for r in batch if r["dense"]]
                    vectors = {}
                    if dense:
                        verify(snapshot)
                        current = step()
                        if not current:
                            return
                        live = {r["id"]: r["stamp"] for r in current["rows"]}
                        if any(live.get(r["id"]) != r["stamp"] for r in dense):
                            snapshot = current
                            continue
                        vectors = dict(
                            zip(
                                (r["id"] for r in dense),
                                embed(snapshot, [r["body"] for r in dense]),
                                strict=True,
                            )
                        )
                    index.save(batch, vectors)
                    existing.update({r["id"]: r["stamp"] for r in batch})
                    snapshot = step()
                    continue
                if snapshot["alias"]:
                    verify(snapshot)
                verified = index.inventory() == stamps and index.verify_sample(
                    rows, snapshot["dimensions"]
                )
                if not verified:
                    raise ValueError("index verification failed")
                current = step()
                if not current:
                    return
                scope = {r["id"]: r["stamp"] for r in current["rows"]} == stamps
                if can_switch(snapshot["seq"], current["seq"], scope, verified):
                    snapshot = step("switch", current["seq"])
                else:
                    snapshot = current
        except Exception:
            step("fail")


@worker(queue="default")
class Rebuild:
    async def process(self, job):
        await asyncio.to_thread(execute, job)


def sweep():
    collections = request("GET", "/collections")["collections"]
    with psycopg.connect(database_url(), autocommit=True) as conn:
        for entry in collections:
            name = entry["name"]
            if not re.fullmatch("ar_[0-9a-f]{32}", name):
                continue
            generation = name[3:]
            index = Collection(generation)
            points = index.inventory()
            verdict = conn.execute(
                "SELECT stale_search_points(%s,%s)", (generation, Jsonb(points))
            ).fetchone()[0]
            if not verdict:
                continue
            if verdict.get("drop"):
                index.drop()
            else:
                index.remove_stale(verdict["stale"], points)


async def clean_indexes(stop):
    while not stop.is_set() and os.getenv("AFTERREAD_QDRANT_URL"):
        try:
            await asyncio.to_thread(sweep)
        except Exception:
            logging.warning("Index cleanup deferred")
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except TimeoutError:
            continue
