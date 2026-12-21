from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from psycopg.rows import dict_row
from pydantic import AwareDatetime, BaseModel, Field

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import Input, Limit, Page, one, page
from afterread.api.models import binding
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.api.sources import get_source
from afterread.modules.knowledge.confirm import invalidate_drafts, lock_reader

router = APIRouter()


class Authorize(Input):
    source_ids: list[UUID] = Field(min_length=1)
    binding_id: UUID
    expires_at: AwareDatetime | None = None


class Grant(BaseModel):
    grant_id: UUID
    source_id: UUID
    binding_id: UUID
    only_run_id: UUID | None = None
    granted_at: datetime
    expires_at: datetime | None = None
    revoked_at: datetime | None = None


class Batch(BaseModel):
    grants: list[Grant]


GRANTS = """SELECT id AS grant_id,source_id,binding_id,only_run_id,granted_at,expires_at,revoked_at
    FROM content_grants WHERE reader_id=%s"""


@router.get("/grants", operation_id="listGrants", response_model_exclude_none=True)
def grants(
    request: Request,
    context: ReaderContext,
    source_id: UUID | None = None,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Grant]:
    conn, reader = context
    return page(
        conn,
        request,
        cursor,
        limit,
        GRANTS + " AND (%s::uuid IS NULL OR source_id=%s)",
        (reader.account_id, source_id, source_id),
        "granted_at,id",
        ("granted_at", "grant_id"),
    )


@router.post(
    "/grants",
    operation_id="grantSources",
    status_code=201,
    response_model_exclude_none=True,
)
def grant(body: Authorize, context: ReaderContext, key: RequestKey) -> Batch:
    conn, reader = context
    owner = reader.account_id
    batch = claim(conn, "grantSources", key, body.model_dump_json())
    if not batch:
        lock_reader(conn, owner)
        conn.execute("SELECT pg_advisory_xact_lock_shared(401,1)")
        item = binding(conn, body.binding_id)
        if not item.enabled:
            raise SessionError(409, "MODEL_BINDING_CONFLICT")
        if len(set(body.source_ids)) != len(body.source_ids) or (
            body.expires_at and body.expires_at <= datetime.now(timezone.utc)
        ):
            raise SessionError(422, "INVALID_INPUT")
        for source in body.source_ids:
            record = get_source(source, context)
            if (record["kind"] == "asset") != (item.purpose == "vision"):
                raise SessionError(422, "INVALID_INPUT")
        batch = uuid4()
        conn.execute(
            """INSERT INTO content_grants(reader_id,source_id,binding_id,batch_id,expires_at)
            SELECT %s,unnest(%s::uuid[]),%s,%s,%s""",
            (owner, body.source_ids, body.binding_id, batch, body.expires_at),
        )
        finish_request(conn, "grantSources", key, batch)
    with conn.cursor(row_factory=dict_row) as cur:
        return {
            "grants": cur.execute(
                GRANTS + " AND batch_id=%s ORDER BY id", (owner, batch)
            ).fetchall()
        }


@router.delete("/grants/{grant_id}", operation_id="revokeGrant", status_code=204)
def revoke(grant_id: UUID, context: ReaderContext, key: RequestKey):
    conn, reader = context
    owner = reader.account_id
    if claim(conn, "revokeGrant", key, str(grant_id)):
        return
    lock_reader(conn, owner)
    one(conn, GRANTS + " AND id=%s", (owner, grant_id))
    conn.execute(
        "UPDATE content_grants SET revoked_at=coalesce(revoked_at,now()) WHERE reader_id=%s AND id=%s",
        (owner, grant_id),
    )
    revoke_outputs(conn,owner,[grant_id])
    finish_request(conn, "revokeGrant", key, grant_id)


def revoke_outputs(conn,owner,grants):
    # Follow only assistant output, never the reader's original question or
    # an independently granted copy of the same input. UNION breaks cycles.
    runs = [
        row[0]
        for row in conn.execute(
            """
        WITH RECURSIVE edges(is_run,node,to_run,target) AS (
            SELECT true,v.ai_run_id,false,s.id FROM ocr_versions v JOIN sources s
              ON (s.reader_id,s.ocr_version_id)=(v.reader_id,v.id) WHERE v.reader_id=current_reader()
            UNION ALL SELECT true,m.ai_run_id,false,s.id FROM messages m JOIN sources s
              ON (s.reader_id,s.message_id)=(m.reader_id,m.id)
              WHERE m.reader_id=%s AND m.speaker='assistant'
            UNION ALL SELECT false,basis_id,false,derived_id FROM source_links WHERE reader_id=%s
            UNION ALL SELECT false,source_id,true,ai_run_id FROM run_inputs WHERE reader_id=%s
        ), affected(is_run,node) AS (
            SELECT true,ai_run_id FROM run_inputs WHERE reader_id=%s AND grant_id=ANY(%s)
            UNION SELECT e.to_run,e.target FROM affected a JOIN edges e USING(is_run,node)
        ) SELECT node FROM affected WHERE is_run
    """,
            (owner, owner, owner, owner, grants),
        )
    ]
    if runs:
        args = (owner, runs)
        conn.execute("""WITH removed AS (UPDATE ocr_versions SET body=NULL,purged_at=now()
            WHERE reader_id=%s AND ai_run_id=ANY(%s) AND purged_at IS NULL RETURNING reader_id,id)
            UPDATE sources s SET invalidated_at=now(),auth_epoch=auth_epoch+1
            FROM removed v WHERE (s.reader_id,s.ocr_version_id)=(v.reader_id,v.id)""",args)
        conn.execute(
            """UPDATE ai_runs SET state='cancelled',finished_at=now() WHERE reader_id=%s AND id=ANY(%s)
            AND state IN ('pending','running')""",
            args,
        )
        conn.execute(
            """UPDATE run_inputs SET delivery='cancelled' WHERE reader_id=%s AND ai_run_id=ANY(%s)
            AND delivery='pending'""",
            args,
        )
        conn.execute(
            """UPDATE content_grants SET revoked_at=now() WHERE reader_id=%s AND only_run_id=ANY(%s)
            AND revoked_at IS NULL""",
            args,
        )
        conn.execute(
            """UPDATE drafts SET state='invalid',payload=NULL,revision=gen_random_uuid()
            WHERE reader_id=%s AND ai_run_id=ANY(%s) AND state IN ('pending','deferred')""",
            args,
        )
        conn.execute(
            """WITH removed AS (UPDATE messages SET body=NULL,purged_at=now()
            WHERE reader_id=%s AND ai_run_id=ANY(%s) AND speaker='assistant' RETURNING reader_id,id)
            UPDATE sources s SET invalidated_at=now(),auth_epoch=auth_epoch+1
            FROM removed m WHERE (s.reader_id,s.message_id)=(m.reader_id,m.id)""",
            args,
        )
        conn.execute("""
            WITH RECURSIVE affected(id) AS (
                SELECT s.id FROM sources s JOIN messages m ON (s.reader_id,s.message_id)=(m.reader_id,m.id)
                WHERE s.reader_id=%s AND m.ai_run_id=ANY(%s) AND m.speaker='assistant'
                UNION SELECT l.derived_id FROM source_links l JOIN affected a ON l.basis_id=a.id WHERE l.reader_id=%s
            ) UPDATE sources SET invalidated_at=now(),auth_epoch=auth_epoch+1
            WHERE reader_id=%s AND profile_version_id IS NOT NULL AND id IN (SELECT id FROM affected)
        """,(*args,owner,owner))
        conn.execute("DELETE FROM recommendations WHERE reader_id=%s AND ai_run_id=ANY(%s)",args)
        invalidate_drafts(conn, owner)
