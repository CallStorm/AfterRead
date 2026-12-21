"""Internal only. Collections are named by server-issued generation UUID."""

import os
import json
from uuid import UUID
from urllib.parse import urlsplit
from http.client import HTTPConnection, HTTPSConnection
from afterread.modules.search.projection import tokens


def request(method, path, body=None, missing=False):
    url = urlsplit(os.environ["AFTERREAD_QDRANT_URL"])
    conn = (HTTPSConnection if url.scheme == "https" else HTTPConnection)(
        url.hostname, url.port, timeout=8
    )
    try:
        conn.request(
            method,
            path,
            None if body is None else json.dumps(body, ensure_ascii=False).encode(),
            {"Content-Type": "application/json"},
        )
        res = conn.getresponse()
        if missing and res.status == 404:
            return None
        if res.status != 200:
            raise OSError("index unavailable", res.status)
        return json.loads(res.read())["result"]
    finally:
        conn.close()


class Collection:
    def __init__(self, generation):
        self.path = "/collections/ar_" + UUID(str(generation)).hex

    def ensure(self, dimensions):
        info = request("GET", self.path, missing=True)
        if info is None:
            request(
                "PUT",
                self.path,
                {
                    "vectors": {"dense": {"size": dimensions, "distance": "Cosine"}}
                    if dimensions
                    else {}
                },
            )
        if not info or "terms" not in info["payload_schema"]:
            request(
                "PUT",
                self.path + "/index?wait=true",
                {
                    "field_name": "terms",
                    "field_schema": {
                        "type": "text",
                        "tokenizer": "whitespace",
                        "min_token_len": 1,
                        "scoring": {"type": "bm25"},
                    },
                },
            )

    def drop(self):
        request("DELETE", self.path, missing=True)

    def inventory(self):
        offset = None
        result = {}
        while True:
            data = request(
                "POST",
                self.path + "/points/scroll",
                {
                    "limit": 256,
                    "offset": offset,
                    "with_payload": ["stamp"],
                    "with_vector": False,
                },
            )
            result.update({p["id"]: p["payload"]["stamp"] for p in data["points"]})
            offset = data.get("next_page_offset")
            if offset is None:
                return result

    def remove(self, ids):
        if ids:
            request(
                "POST", self.path + "/points/delete?wait=true", {"points": list(ids)}
            )

    def remove_stale(self, ids, points):
        # A concurrent writer may have refreshed this ID after the scan.
        for key in ids:
            request(
                "POST",
                self.path + "/points/delete?wait=true",
                {
                    "filter": {
                        "must": [
                            {"has_id": [key]},
                            {"key": "stamp", "match": {"value": points[key]}},
                        ]
                    }
                },
            )

    def verify_sample(self, rows, dimensions):
        sample = {r["id"]: r for r in rows[:4]}
        dense = next((r for r in rows if r["dense"]), None)
        if dense:
            sample[dense["id"]] = dense
        if not sample:
            return True
        points = request(
            "POST",
            self.path + "/points",
            {"ids": list(sample), "with_payload": True, "with_vector": True},
        )
        if {p["id"] for p in points} != sample.keys():
            return False
        for point in points:
            row = sample[point["id"]]
            if point["payload"] != {
                "terms": tokens(row["body"]),
                "stamp": row["stamp"],
            }:
                return False
            vector = point.get("vector") or {}
            if len(vector.get("dense", [])) != (dimensions if row["dense"] else 0):
                return False
        return True

    def save(self, rows, vectors):
        points = [
            dict(
                id=r["id"],
                payload=dict(terms=tokens(r["body"]), stamp=r["stamp"]),
                vector={"dense": vectors[r["id"]]} if r["id"] in vectors else {},
            )
            for r in rows
        ]
        if points:
            request("PUT", self.path + "/points?wait=true", {"points": points})

    def query(self, query, ids, vector, dense_ids, limit):
        def lane(using, q, allowed):
            return {
                "using": using,
                "query": q,
                "filter": {"must": [{"has_id": list(allowed)}]},
                "limit": limit,
            }

        text = lane("terms", {"text": tokens(query, query=True)}, ids)
        body = text
        if vector and dense_ids:
            body = {
                "prefetch": [text, lane("dense", vector, dense_ids)],
                "query": {"fusion": "rrf"},
                "limit": limit,
            }
        data = request(
            "POST", self.path + "/points/query", body | {"with_payload": ["stamp"]}
        )
        return [(p["id"], p["payload"]["stamp"]) for p in data["points"]]
