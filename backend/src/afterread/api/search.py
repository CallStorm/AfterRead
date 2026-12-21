from http.client import HTTPException
from typing import Literal
from uuid import UUID
from datetime import date

from fastapi import APIRouter
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, model_validator

from afterread.adapters.postgres import finish_request
from afterread.adapters.qdrant import Collection
from afterread.api.assets import claim
from afterread.api.jobs import Job, get_job
from afterread.api.library import Input, Text, get_reading
from afterread.api.models import local_choice, verify
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.api.sources import get_source
from afterread.jobs.dispatch import deliver
from afterread.jobs.rebuild import embed
from afterread.modules.knowledge.confirm import lock_reader

router = APIRouter()


class Search(Input):
    query: Text
    mode: Literal["exact", "bm25", "hybrid"]
    reading_id: UUID | None = None
    cursor: str | None = Field(None, pattern=r"^[1-9][0-9]{0,6}$")
    limit: int = Field(20, ge=1, le=100)
    embedding_binding_id: UUID | None = None
    consent: Literal["once"] | None = None

    @model_validator(mode="after")
    def consent_matches(self):
        hybrid = self.mode == "hybrid"
        if hybrid != bool(self.embedding_binding_id) or hybrid != bool(self.consent):
            raise ValueError("invalid consent")
        return self


class Rebuild(Input):
    mode: Literal["text_only", "hybrid"]
    scope: Literal["authorized_sources"]
    binding_id: UUID | None = None

    @model_validator(mode="after")
    def scope_matches(self):
        if (self.mode == "hybrid") != bool(self.binding_id):
            raise ValueError("invalid model")
        return self


class Hit(BaseModel):
    source_id: UUID
    kind: str
    snippet: str
    reading_id: UUID | None = None


class Results(BaseModel):
    items: list[Hit]
    applied: Literal["exact", "bm25", "hybrid"]
    next_cursor: str | None = None
    degraded_reason: str | None = None
    total: int | None = None


@router.post(
    "/index-rebuilds",
    operation_id="rebuildIndex",
    status_code=202,
    response_model_exclude_none=True,
)
def rebuild(body: Rebuild, context: ReaderContext, key: RequestKey) -> Job:
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    prior = claim(conn, "rebuildIndex", key, body.model_dump_json())
    if prior:
        return get_job(prior, context)
    if body.binding_id:
        model = local_choice(conn, "embedding")
        if model.binding_id != body.binding_id:
            raise SessionError(409, "MODEL_BINDING_CONFLICT")
        verify(model)
    if (
        conn.execute(
            "SELECT FROM index_generations WHERE reader_id=%s AND state='building'",
            (owner,),
        ).fetchone()
        is not None
    ):
        raise SessionError(409, "REBUILD_IN_PROGRESS")
    generation = conn.execute(
        "INSERT INTO index_generations(reader_id,binding_id,state) VALUES(%s,%s,'building') RETURNING id",
        (owner, body.binding_id),
    ).fetchone()[0]
    job, version = conn.execute(
        """INSERT INTO jobs(reader_id,generation_id,kind,dedup_key)
        VALUES(%s,%s,'rebuild',%s) RETURNING id,version""",
        (owner, generation, "rebuild:" + str(generation)),
    ).fetchone()
    deliver(conn, owner, job, version, rebuild=True)
    finish_request(conn, "rebuildIndex", key, job)
    return get_job(job, context)


MATERIAL = """SELECT * FROM my_material(%s) AS m(id uuid,kind text,reading_id uuid,body text,
    created_at timestamptz,stamp text,dense boolean)"""


def materials(conn, binding):
    with conn.cursor(row_factory=dict_row) as cur:
        return {
            str(r["id"]): r | {"id": str(r["id"])}
            for r in cur.execute(MATERIAL, (binding,))
        }


def exact(conn, query, reading, offset, limit):
    try:
        day = date.fromisoformat(query)
    except ValueError:
        day = None
    sql = (
        "WITH matches AS ("
        + MATERIAL
        + """ WHERE (%s::uuid IS NULL OR reading_id=%s)
        AND (id::text=%s OR strpos(lower(body),lower(%s))>0 OR
            (created_at AT TIME ZONE (SELECT timezone FROM accounts WHERE id=current_reader()))::date=%s)
        )
        SELECT counts.total,page.* FROM (SELECT count(*) AS total FROM matches) counts
        LEFT JOIN (SELECT * FROM matches ORDER BY created_at,id LIMIT %s OFFSET %s) page ON true
        ORDER BY page.created_at,page.id"""
    )
    with conn.cursor(row_factory=dict_row) as cur:
        page = cur.execute(
            sql, (None, reading, reading, query, query, day, limit, offset)
        ).fetchall()
        return [r for r in page if r["id"]], page[0]["total"]


def ranked(context, body, offset, repeated):
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    active = conn.execute(
        """SELECT g.id,g.binding_id,m.dimensions FROM index_generations g
        LEFT JOIN model_bindings m ON m.id=g.binding_id WHERE g.reader_id=%s AND g.state='active'""",
        (owner,),
    ).fetchone()
    if not active:
        active = conn.execute(
            "INSERT INTO index_generations(reader_id,state) VALUES(%s,'active') RETURNING id,binding_id,NULL::int",
            (owner,),
        ).fetchone()
    generation, binding, dimensions = active
    rows = materials(conn, binding)
    index = Collection(generation)
    index.ensure(dimensions)
    existing = index.inventory()
    index.remove(existing.keys() - rows.keys())
    # Changed items are immediately searchable locally. No automatic external sends.
    changed = [
        r
        for k, r in rows.items()
        if existing.get(k, "").removesuffix("/text") != r["stamp"]
    ]
    for i in range(0, len(changed), 32):
        index.save(
            [r | {"stamp": r["stamp"] + "/text"} for r in changed[i : i + 32]], {}
        )
    allowed = {
        k: r
        for k, r in rows.items()
        if not body.reading_id or r["reading_id"] == body.reading_id
    }
    dense = [
        k for k, r in allowed.items() if r["dense"] and existing.get(k) == r["stamp"]
    ]
    vector = None
    reason = None
    if body.mode == "hybrid":
        reason = "INDEX_NOT_READY"
        if dense and binding == body.embedding_binding_id and not repeated:
            try:
                model = local_choice(conn, "embedding")
                if binding == model.binding_id:
                    verify(model)
                    vector = embed(model.model_dump(), [body.query])[0]
                    reason = None
            except (
                ValueError,
                KeyError,
                TypeError,
                OSError,
                HTTPException,
                SessionError,
                IndexError,
            ):
                reason = "MODEL_UNAVAILABLE"
    if not allowed:
        return [], "bm25", reason
    limit = min(len(allowed), offset + body.limit + 1)
    try:
        hits = index.query(body.query, allowed, vector, dense, limit)
    except OSError:
        if not vector:
            raise
        hits = index.query(body.query, allowed, None, [], limit)
        vector = None
        reason = "MODEL_UNAVAILABLE"
    current = materials(conn, binding)
    return (
        [
            current[k]
            for k, stamp in hits
            if k in allowed
            and k in current
            and stamp.removesuffix("/text") == current[k]["stamp"]
        ],
        "hybrid" if vector else "bm25",
        reason,
    )


@router.post("/search", operation_id="findHistory", response_model_exclude_none=True)
def search(body: Search, context: ReaderContext, key: RequestKey) -> Results:
    conn, reader = context
    if body.reading_id:
        get_reading(body.reading_id, context)
    offset = int(body.cursor or 0)
    total = None
    if body.mode == "exact":
        page, total = exact(conn, body.query, body.reading_id, offset, body.limit)
        count = total
        applied, reason = "exact", None
    else:
        repeated = False
        if body.mode == "hybrid":
            repeated = claim(conn, "findHistory", key, body.model_dump_json())
            if not repeated:
                finish_request(conn, "findHistory", key, key)
        try:
            rows, applied, reason = ranked(context, body, offset, repeated)
        except (OSError, HTTPException, KeyError, ValueError, TypeError):
            raise SessionError(503, "INDEX_UNAVAILABLE") from None
        count = len(rows)
        page = rows[offset : offset + body.limit]
    items = []
    for row in page:
        try:
            get_source(row["id"], context)
        except SessionError:
            continue
        text = row["body"]
        start = max(0, text.lower().find(body.query.lower()) - 30)
        items.append(
            Hit(
                source_id=row["id"],
                kind=row["kind"],
                reading_id=row["reading_id"],
                snippet=text[start : start + 160],
            )
        )
    end = offset + body.limit
    return Results(
        items=items,
        applied=applied,
        total=total,
        degraded_reason=reason,
        next_cursor=str(end) if count > end else None,
    )
