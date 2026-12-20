from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import AwareDatetime, BaseModel, Field, StrictInt, model_validator

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import BOOK, Input, Limit, Page, Text, one, page
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.api.sources import SOURCE
from afterread.modules.knowledge.confirm import invalidate_drafts, lock_reader
from afterread.modules.practice.history import append_event

router = APIRouter()
State = Literal["planned", "tried", "reviewed", "stopped"]
Action = Literal["amend", "attempt", "result", "not_yet", "postpone", "stop"]


class AddEvent(Input):
    expected_seq: StrictInt = Field(ge=1)
    kind: Action
    occurred_at: AwareDatetime
    text: Text | None = None
    next_followup_at: AwareDatetime | None = None
    source_ids: list[UUID] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_action(self):
        if self.kind == "postpone" and not self.next_followup_at:
            raise ValueError("missing date")
        if self.kind == "stop" and self.next_followup_at:
            raise ValueError("unexpected date")
        if self.kind in ("attempt", "result") and not self.text:
            raise ValueError("missing record")
        if self.kind == "amend" and not (self.text or self.source_ids):
            raise ValueError("empty amendment")
        return self


class PracticeEvent(BaseModel):
    event_id: UUID
    source_id: UUID
    seq: int
    kind: Action | Literal["plan"]
    occurred_at: datetime
    text: str | None = None
    expected_result: str | None = None
    next_followup_at: datetime | None = None
    source_ids: list[UUID]


class Practice(BaseModel):
    practice_id: UUID
    state: State
    last_seq: int
    next_followup_at: datetime | None = None
    plan: PracticeEvent


class PracticePage(Page[Practice]):
    total_count: int
    tried_count: int


class Progress(BaseModel):
    reading_count: int
    reading_days: int
    card_count: int
    revision_count: int
    practice_count: int
    tried_practice_count: int


def practice_links(context, ids):
    conn, reader = context
    if len(ids) != len(set(ids)):
        raise SessionError(422, "INVALID_REQUEST")
    for sid in sorted(ids):
        row = one(conn, SOURCE + " FOR SHARE OF s", (reader.account_id, sid))
        if row["kind"] not in ("note_version", "card_version"):
            raise SessionError(422, "INVALID_REQUEST")
    return [(sid, "basis") for sid in ids]


EVENT = """
    SELECT e.id AS event_id,s.id AS source_id,e.seq,e.kind,e.occurred_at,e.text,
        e.expected_result,e.next_followup_at,
        ARRAY(SELECT l.basis_id FROM source_links l
              WHERE (l.reader_id,l.derived_id)=(s.reader_id,s.id) ORDER BY l.position) AS source_ids
    FROM practice_events e JOIN sources s ON (s.reader_id,s.event_id)=(e.reader_id,e.id)
    WHERE s.deleted_at IS NULL
"""
PRACTICE = (
    """
    SELECT p.id AS practice_id,p.created_at,p.state,p.last_seq,p.next_followup_at,
        row_to_json(plan) AS plan FROM practices p CROSS JOIN LATERAL (
"""
    + EVENT
    + """
        AND (e.reader_id,e.practice_id)=(p.reader_id,p.id) AND e.seq=1
    ) plan
"""
)
# Follow basis links only, so a related card never transfers its practice to another book.
ASSOCIATIONS = """
    WITH RECURSIVE basis(reader_id,practice_id,id) AS (
        SELECT e.reader_id,e.practice_id,l.basis_id FROM practice_events e
        JOIN sources s ON (s.reader_id,s.event_id)=(e.reader_id,e.id)
        JOIN source_links l ON (l.reader_id,l.derived_id)=(s.reader_id,s.id)
        WHERE e.reader_id=%s AND s.deleted_at IS NULL
        UNION
        SELECT b.reader_id,b.practice_id,l.basis_id FROM basis b
        JOIN sources s ON (s.reader_id,s.id)=(b.reader_id,b.id)
        JOIN source_links l ON (l.reader_id,l.derived_id)=(b.reader_id,b.id)
        WHERE s.card_version_id IS NOT NULL AND l.relation='basis'
            AND s.invalidated_at IS NULL AND s.deleted_at IS NULL
    ), associations AS (
        SELECT b.practice_id,v.card_id,r.library_book_id AS book_id FROM basis b
        JOIN sources s ON (s.reader_id,s.id)=(b.reader_id,b.id)
        LEFT JOIN card_versions v ON (v.reader_id,v.id)=(s.reader_id,s.card_version_id)
        LEFT JOIN note_versions nv ON (nv.reader_id,nv.id)=(s.reader_id,s.note_version_id)
        LEFT JOIN notes n ON (n.reader_id,n.id)=(nv.reader_id,nv.note_id)
        LEFT JOIN reading_runs r ON (r.reader_id,r.id)=(s.reader_id,coalesce(n.run_id,v.run_id))
            AND r.deleted_at IS NULL
        WHERE s.invalidated_at IS NULL AND s.deleted_at IS NULL
    )
"""
FILTER = """
    WHERE p.reader_id=%s AND p.deleted_at IS NULL
    AND (%s::uuid IS NULL OR p.id IN (SELECT practice_id FROM associations WHERE book_id=%s))
    AND (%s::uuid IS NULL OR p.id IN (SELECT practice_id FROM associations WHERE card_id=%s))
    AND (%s::text IS NULL OR p.state=%s)
"""
COUNTS = """
    SELECT count(*) AS total_count,count(*) FILTER(WHERE EXISTS(
        SELECT FROM practice_events e WHERE (e.reader_id,e.practice_id)=(p.reader_id,p.id)
        AND e.kind IN ('attempt','result'))) AS tried_count FROM practices p
"""


def counts(conn, args):
    return one(conn, ASSOCIATIONS + COUNTS + FILTER, args)


@router.get(
    "/practices", operation_id="listPractices", response_model_exclude_none=True
)
def practices(
    request: Request,
    context: ReaderContext,
    book_id: UUID | None = None,
    card_id: UUID | None = None,
    state: State | None = None,
    cursor: str | None = None,
    limit: Limit = 20,
) -> PracticePage:
    conn, reader = context
    args = (
        reader.account_id,
        reader.account_id,
        book_id,
        book_id,
        card_id,
        card_id,
        state,
        state,
    )
    result = page(
        conn,
        request,
        cursor,
        limit,
        ASSOCIATIONS + PRACTICE + FILTER,
        args,
        "p.created_at,p.id",
        ("created_at", "practice_id"),
    )
    return result | counts(conn, args)


@router.get(
    "/practices/{practice_id}",
    operation_id="getPractice",
    response_model_exclude_none=True,
)
def practice(practice_id: UUID, context: ReaderContext) -> Practice:
    conn, reader = context
    return one(
        conn,
        PRACTICE + " WHERE p.reader_id=%s AND p.id=%s AND p.deleted_at IS NULL",
        (reader.account_id, practice_id),
    )


def lock_practice(conn, owner, pid):
    return one(
        conn,
        """SELECT state,last_seq,next_followup_at FROM practices
        WHERE reader_id=%s AND id=%s AND deleted_at IS NULL FOR UPDATE""",
        (owner, pid),
    )


@router.get(
    "/practices/{practice_id}/events",
    operation_id="listPracticeEvents",
    response_model_exclude_none=True,
)
def events(
    practice_id: UUID,
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[PracticeEvent]:
    conn, reader = context
    practice(practice_id, context)
    return page(
        conn,
        request,
        cursor,
        limit,
        EVENT + " AND e.reader_id=%s AND e.practice_id=%s",
        (reader.account_id, practice_id),
        "e.seq",
        ("seq",),
    )


@router.post(
    "/practices/{practice_id}/events",
    operation_id="recordFollowUp",
    status_code=201,
    response_model_exclude_none=True,
)
def record(
    practice_id: UUID, body: AddEvent, context: ReaderContext, key: RequestKey
) -> PracticeEvent:
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    source = claim(
        conn, "recordFollowUp", key, f"{practice_id}:{body.model_dump_json()}"
    )
    if not source:
        old = lock_practice(conn, owner, practice_id)
        if old["last_seq"] != body.expected_seq or old["state"] == "stopped":
            raise SessionError(409, "REVISION_CONFLICT")
        links = practice_links(context, body.source_ids or [])
        state = {"attempt": "tried", "result": "reviewed", "stop": "stopped"}.get(
            body.kind, old["state"]
        )
        due = body.next_followup_at
        if body.kind == "amend" and due is None:
            due = old["next_followup_at"]
        source = append_event(
            conn,
            owner,
            practice_id,
            old["last_seq"] + 1,
            body.kind,
            body.occurred_at,
            body.text,
            due,
            links,
        )
        conn.execute(
            """UPDATE practices SET state=%s,last_seq=last_seq+1,next_followup_at=%s
                     WHERE reader_id=%s AND id=%s""",
            (state, due, owner, practice_id),
        )
        finish_request(conn, "recordFollowUp", key, source)
    return one(conn, EVENT + " AND e.reader_id=%s AND s.id=%s", (owner, source))


@router.delete(
    "/practices/{practice_id}", operation_id="deletePractice", status_code=204
)
def delete(practice_id: UUID, context: ReaderContext, key: RequestKey):
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    if claim(conn, "deletePractice", key, str(practice_id)):
        return
    lock_practice(conn, owner, practice_id)
    conn.execute(
        """UPDATE practices SET deleted_at=now(),next_followup_at=NULL
        WHERE reader_id=%s AND id=%s""",
        (owner, practice_id),
    )
    conn.execute(
        """UPDATE sources s SET deleted_at=now(),invalidated_at=now(),
        searchable=false,cross_book=false,auth_epoch=auth_epoch+1 FROM practice_events e
        WHERE (s.reader_id,s.event_id)=(e.reader_id,e.id) AND e.reader_id=%s AND e.practice_id=%s""",
        (owner, practice_id),
    )
    invalidate_drafts(conn, owner)
    finish_request(conn, "deletePractice", key, practice_id)


@router.get("/books/{book_id}/progress", operation_id="getBookProgress")
def progress(book_id: UUID, context: ReaderContext) -> Progress:
    conn, reader = context
    owner = reader.account_id
    one(conn, BOOK + " AND b.id=%s", (owner, book_id))
    stats = one(
        conn,
        """
        WITH runs AS (SELECT reader_id,id FROM reading_runs
            WHERE reader_id=%s AND library_book_id=%s AND deleted_at IS NULL)
        SELECT (SELECT count(*) FROM runs) AS reading_count,
            (SELECT count(DISTINCT s.local_day) FROM runs r JOIN reading_sessions s
                ON (s.reader_id,s.run_id)=(r.reader_id,r.id)) AS reading_days,
            count(DISTINCT v.card_id) AS card_count,
            count(*) FILTER(WHERE v.version_no>1) AS revision_count
        FROM runs r JOIN card_versions v ON (v.reader_id,v.run_id)=(r.reader_id,r.id)
        WHERE v.purged_at IS NULL""",
        (owner, book_id),
    )
    actions = counts(conn, (owner, owner, book_id, book_id, None, None, None, None))
    return Progress(
        **stats,
        practice_count=actions["total_count"],
        tried_practice_count=actions["tried_count"],
    )
