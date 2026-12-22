from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, model_validator

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import Input, Limit, Page, Text, get_reading, one, page
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.api.sources import get_source
from afterread.companion.context import check_scope
from afterread.modules.reading.visibility import require_discussion
from afterread.modules.knowledge.confirm import lock_reader

router = APIRouter()
Scenario = Literal[
    "recommend", "guide", "discuss", "organize", "compare", "review_feedback"
]


class Open(Input):
    scope: Literal["run", "library"]
    reading_id: UUID | None = None

    @model_validator(mode="after")
    def scope_matches(self):
        if (self.scope == "run") != bool(self.reading_id):
            raise ValueError("invalid scope")
        return self


class Thread(BaseModel):
    scope: Literal["run", "library"]
    reading_id: UUID | None = None
    thread_id: UUID
    created_at: datetime


class Citation(BaseModel):
    source_id: UUID
    kind: Literal["quote", "reference"]
    location: str | None = None


class Message(BaseModel):
    citations: list[Citation] | None = None
    message_id: UUID
    thread_id: UUID
    seq: int
    speaker: Literal["reader", "assistant"]
    state: Literal["partial", "complete", "interrupted"]
    created_at: datetime
    body: str | None = None
    source_id: UUID | None = None
    ai_run_id: UUID | None = None


class Prepare(Input):
    scenario: Scenario
    question: Text
    binding_id: UUID
    consent: Literal["once"]
    selected_source_ids: list[UUID] = Field(default_factory=list, min_length=1)
    exclude_source_ids: list[UUID] = Field(default_factory=list, min_length=1)
    initial_note_version_id: UUID | None = None
    attempt_id: UUID | None = None
    prompt_version_id: UUID | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        for ids in (self.selected_source_ids, self.exclude_source_ids):
            if len(ids) != len(set(ids)):
                raise ValueError("duplicate source")
        if (self.scenario == "compare") != bool(self.initial_note_version_id) or (
            self.scenario == "review_feedback"
        ) != bool(self.attempt_id):
            raise ValueError("invalid scenario")
        return self


class Run(BaseModel):
    error_code: str | None = None
    ai_run_id: UUID
    thread_id: UUID
    scenario: Scenario
    state: Literal["pending", "running", "done", "failed", "cancelled", "unknown"]
    question_message_id: UUID
    draft_ids: list[UUID]
    recommendation_ids: list[UUID] = Field(default_factory=list)
    answer: Message | None = None


THREAD = "SELECT id AS thread_id,scope,run_id AS reading_id,created_at FROM threads WHERE reader_id=%s"


def answer_sources(context, message_id, run_id, *, quotes_only=False):
    conn, reader = context
    sources = []
    citations = []
    for sid, relation, locator in conn.execute(
        """
        SELECT l.basis_id,l.relation,l.locator FROM sources s JOIN source_links l
        ON (s.reader_id,s.id)=(l.reader_id,l.derived_id)
        JOIN run_inputs i ON (i.reader_id,i.source_id)=(l.reader_id,l.basis_id)
        JOIN content_grants g ON (g.reader_id,g.id,g.source_id)=(i.reader_id,i.grant_id,i.source_id)
        WHERE s.reader_id=%s AND s.message_id=%s AND s.invalidated_at IS NULL AND s.deleted_at IS NULL
        AND i.ai_run_id=%s AND i.delivery='responded' AND g.revoked_at IS NULL
        AND (g.expires_at IS NULL OR g.expires_at>clock_timestamp())
        AND l.relation IN ('citation','basis') ORDER BY l.position
    """,
        (reader.account_id, message_id, run_id),
    ).fetchall():
        if quotes_only and relation != "citation":
            continue
        try:
            get_source(sid, context)
        except SessionError:
            continue
        sources.append(sid)
        if relation == "citation":
            location = None
            if locator and "start" in locator and "length" in locator:
                start, length = locator["start"], locator["length"]
                location = f"第 {start + 1}–{start + length} 字"
            citations.append(Citation(source_id=sid, kind="quote", location=location))
    return sources, citations


def attach_citations(context, message):
    if message and message["speaker"] == "assistant" and message["state"] == "complete":
        _, quotes = answer_sources(
            context, message["message_id"], message["ai_run_id"], quotes_only=True
        )
        if quotes:
            message["citations"] = quotes


MESSAGE = """SELECT m.id AS message_id,m.thread_id,m.seq,m.speaker,m.state,m.created_at,m.body,m.ai_run_id,s.id AS source_id
    FROM messages m LEFT JOIN sources s ON (s.reader_id,s.message_id)=(m.reader_id,m.id)
    WHERE m.reader_id=%s AND m.purged_at IS NULL"""


@router.get("/threads", operation_id="listThreads", response_model_exclude_none=True)
def threads(
    request: Request,
    context: ReaderContext,
    reading_id: UUID | None = None,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Thread]:
    conn, reader = context
    return page(
        conn,
        request,
        cursor,
        limit,
        THREAD + " AND (%s::uuid IS NULL OR run_id=%s)",
        (reader.account_id, reading_id, reading_id),
        "created_at,id",
        ("created_at", "thread_id"),
    )


@router.post(
    "/threads",
    operation_id="openThread",
    status_code=201,
    response_model_exclude_none=True,
)
def open_thread(body: Open, context: ReaderContext, key: RequestKey) -> Thread:
    conn, reader = context
    owner = reader.account_id
    target = claim(conn, "openThread", key, body.model_dump_json())
    if not target:
        if body.reading_id:
            get_reading(body.reading_id, context)
        target = conn.execute(
            "INSERT INTO threads(reader_id,scope,run_id) VALUES(%s,%s,%s) RETURNING id",
            (owner, body.scope, body.reading_id),
        ).fetchone()[0]
        finish_request(conn, "openThread", key, target)
    return one(conn, THREAD + " AND id=%s", (owner, target))


@router.get(
    "/threads/{thread_id}/messages",
    operation_id="listMessages",
    response_model_exclude_none=True,
)
def messages(
    thread_id: UUID,
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Message]:
    conn, reader = context
    require_discussion(conn, reader.account_id)
    args = (reader.account_id, thread_id)
    one(conn, THREAD + " AND id=%s", args)
    result = page(
        conn,
        request,
        cursor,
        limit,
        MESSAGE + " AND m.thread_id=%s",
        args,
        "m.seq",
        ("seq",),
    )
    for message in result["items"]:
        attach_citations(context, message)
    return result


@router.get(
    "/ai-runs/{ai_run_id}", operation_id="getRun", response_model_exclude_none=True
)
def get_run(ai_run_id: UUID, context: ReaderContext) -> Run:
    conn, reader = context
    require_discussion(conn, reader.account_id)
    args = (reader.account_id, ai_run_id)
    if conn.execute(
        "SELECT 1 FROM ai_runs WHERE reader_id=%s AND id=%s AND state='running' AND lease_expires_at<=clock_timestamp()",
        args,
    ).fetchone():
        conn.execute("SELECT expire_ai_runs()")
    result = one(
        conn,
        """SELECT r.id AS ai_run_id,r.thread_id,r.scenario,r.state,q.id AS question_message_id,
        ARRAY(SELECT c.id FROM recommendations c WHERE (c.reader_id,c.ai_run_id)=(r.reader_id,r.id) ORDER BY c.rank) AS recommendation_ids,
        ARRAY(SELECT d.id FROM drafts d WHERE (d.reader_id,d.ai_run_id)=(r.reader_id,r.id) AND d.state!='invalid') AS draft_ids
        FROM ai_runs r JOIN messages q ON (q.reader_id,q.ai_run_id)=(r.reader_id,r.id)
        WHERE r.reader_id=%s AND r.id=%s AND q.speaker='reader'""",
        args,
    )
    with conn.cursor(row_factory=dict_row) as cur:
        result["answer"] = cur.execute(
            MESSAGE
            + " AND m.ai_run_id=%s AND m.speaker='assistant' ORDER BY m.seq DESC LIMIT 1",
            args,
        ).fetchone()
    attach_citations(context, result["answer"])
    return result


@router.post(
    "/threads/{thread_id}/runs",
    operation_id="prepareRun",
    status_code=201,
    response_model_exclude_none=True,
)
def prepare(
    thread_id: UUID, body: Prepare, context: ReaderContext, key: RequestKey
) -> Run:
    conn, reader = context
    owner = reader.account_id
    if prior := claim(conn, "prepareRun", key, f"{thread_id}:{body.model_dump_json()}"):
        return get_run(prior, context)
    lock_reader(conn, owner)
    thread = one(
        conn,
        "SELECT run_id AS reading_id,closed_at FROM threads WHERE reader_id=%s AND id=%s",
        (owner, thread_id),
    )
    check_scope(
        context,
        thread,
        body.model_dump() | {"prompt_id": body.prompt_version_id},
        set(body.selected_source_ids),
        set(body.exclude_source_ids),
    )
    run = conn.execute(
        """INSERT INTO ai_runs(reader_id,thread_id,scenario,binding_id,initial_note_version_id,attempt_id,prompt_id,template_revision,state)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'pending') RETURNING id""",
        (
            owner,
            thread_id,
            body.scenario,
            body.binding_id,
            body.initial_note_version_id,
            body.attempt_id,
            body.prompt_version_id,
            str(body.prompt_version_id or "1"),
        ),
    ).fetchone()[0]
    question = conn.execute(
        """INSERT INTO messages(reader_id,thread_id,seq,speaker,body,state,ai_run_id)
        SELECT %s,%s,coalesce(max(seq),0)+1,'reader',%s,'complete',%s FROM messages WHERE reader_id=%s AND thread_id=%s RETURNING id""",
        (owner, thread_id, body.question, run, owner, thread_id),
    ).fetchone()[0]
    source = conn.execute(
        "INSERT INTO sources(reader_id,message_id) VALUES(%s,%s) RETURNING id",
        (owner, question),
    ).fetchone()[0]
    for choice, ids in (
        ("selected", body.selected_source_ids),
        ("excluded", body.exclude_source_ids),
    ):
        conn.execute(
            """INSERT INTO run_source_choices(reader_id,ai_run_id,source_id,choice)
            SELECT %s,%s,unnest(%s::uuid[]),%s""",
            (owner, run, ids, choice),
        )
    conn.execute(
        """WITH granted AS (
        INSERT INTO content_grants(reader_id,source_id,binding_id,only_run_id)
        SELECT %s,unnest(%s::uuid[]),%s,%s RETURNING reader_id,only_run_id,source_id,id)
        INSERT INTO run_inputs(reader_id,ai_run_id,step_no,source_id,grant_id,delivery)
        SELECT reader_id,only_run_id,1,source_id,id,'pending' FROM granted""",
        (owner, [source, *body.selected_source_ids], body.binding_id, run),
    )
    finish_request(conn, "prepareRun", key, run)
    return get_run(run, context)
