from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, StrictBool

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import Input, Limit, Page, one, page
from afterread.api.notes import Document
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.modules.knowledge.confirm import invalidate_drafts, lock_reader
from afterread.modules.reading.visibility import PROTECTED, require_history

router = APIRouter()


class CardVersion(BaseModel):
    card_id: UUID
    version_id: UUID
    version_no: int
    source_id: UUID
    reading_id: UUID | None = None
    title: str
    doc: Document
    topics: list[str] | None = None
    review_question: str | None = None
    change_reason: str | None = None
    source_ids: list[UUID]
    confirmed_at: datetime


class Schedule(BaseModel):
    card_id: UUID
    state: Literal["active", "paused", "stopped"]
    next_due_at: datetime | None = None
    completed_count: int
    last_answered_at: datetime | None = None
    revision: str


class Card(BaseModel):
    card_id: UUID
    current: CardVersion
    archived: bool
    schedule: Schedule | None = None


class Archive(Input):
    archived: StrictBool
    base_version_id: UUID


VERSION = """
    SELECT to_jsonb(rs) AS schedule,c.id AS card_id,c.archived_at IS NOT NULL AS archived,v.id AS version_id,
        v.version_no,v.plain_text,v.title,v.run_id AS reading_id,v.doc,v.topics,v.review_question,
        v.change_reason,v.confirmed_at,s.id AS source_id,
        ARRAY(SELECT l.basis_id FROM source_links l
              WHERE (l.reader_id,l.derived_id)=(s.reader_id,s.id)
              GROUP BY l.basis_id ORDER BY min(l.position),l.basis_id) AS source_ids
    FROM cards c JOIN card_versions v ON (v.reader_id,v.card_id)=(c.reader_id,c.id)
    JOIN sources s ON (s.reader_id,s.card_version_id)=(v.reader_id,v.id)
    LEFT JOIN review_schedules rs ON (rs.reader_id,rs.card_id)=(c.reader_id,c.id)
    WHERE c.reader_id=%s AND c.deleted_at IS NULL AND v.purged_at IS NULL
        AND s.deleted_at IS NULL AND s.invalidated_at IS NULL
"""
CURRENT = """ AND v.version_no=(SELECT max(x.version_no) FROM card_versions x
    WHERE (x.reader_id,x.card_id)=(c.reader_id,c.id))"""


def as_card(row):
    return Card(
        card_id=row["card_id"],
        archived=row["archived"],
        schedule=row["schedule"],
        current=CardVersion(**row),
    )


@router.get("/cards", operation_id="listCards", response_model_exclude_none=True)
def cards(
    request: Request,
    context: ReaderContext,
    reading_id: UUID | None = None,
    archived: bool = False,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Card]:
    conn, reader = context
    result = page(
        conn,
        request,
        cursor,
        limit,
        VERSION
        + CURRENT
        + " AND NOT "
        + PROTECTED
        + """
        AND (c.archived_at IS NOT NULL)=%s
        AND (%s::uuid IS NULL OR EXISTS (SELECT FROM card_versions past
             WHERE (past.reader_id,past.card_id)=(c.reader_id,c.id)
             AND past.run_id=%s AND past.purged_at IS NULL))
        """,
        (reader.account_id, archived, reading_id, reading_id),
        "v.confirmed_at,c.id",
        ("confirmed_at", "card_id"),
    )
    result["items"] = [as_card(row) for row in result["items"]]
    return result


@router.get("/cards/{card_id}", operation_id="getCard", response_model_exclude_none=True)
def get_card(card_id: UUID, context: ReaderContext) -> Card:
    conn, reader = context
    require_history(conn, reader.account_id, card_id)
    return load_card(card_id, context)


def load_card(card_id, context):
    conn, reader = context
    return as_card(one(conn, VERSION + CURRENT + " AND c.id=%s", (reader.account_id, card_id)))


@router.get(
    "/cards/{card_id}/versions",
    operation_id="listCardVersions",
    response_model_exclude_none=True,
)
def versions(
    card_id: UUID,
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[CardVersion]:
    conn, reader = context
    get_card(card_id, context)
    return page(
        conn,
        request,
        cursor,
        limit,
        VERSION + " AND c.id=%s",
        (reader.account_id, card_id),
        "v.version_no",
        ("version_no",),
    )


@router.get(
    "/cards/{card_id}/versions/{version_id}",
    operation_id="getCardVersion",
    response_model_exclude_none=True,
)
def get_version(card_id: UUID, version_id: UUID, context: ReaderContext) -> CardVersion:
    conn, reader = context
    require_history(conn, reader.account_id, card_id)
    return version(card_id, version_id, context)


def version(card_id, version_id, context):
    conn, reader = context
    return one(
        conn,
        VERSION + " AND c.id=%s AND v.id=%s",
        (reader.account_id, card_id, version_id),
    )


def lock_card(context, card_id):
    conn, reader = context
    return one(
        conn,
        VERSION + CURRENT + " AND c.id=%s FOR UPDATE OF c",
        (reader.account_id, card_id),
    )


@router.put(
    "/cards/{card_id}/archive",
    operation_id="archiveCard",
    response_model_exclude_none=True,
)
def archive(card_id: UUID, body: Archive, context: ReaderContext, key: RequestKey) -> Card:
    conn, reader = context
    lock_reader(conn, reader.account_id)
    if not claim(conn, "archiveCard", key, f"{card_id}:{body.model_dump_json()}"):
        if lock_card(context, card_id)["version_id"] != body.base_version_id:
            raise SessionError(409, "CARD_VERSION_CONFLICT")
        conn.execute(
            """UPDATE cards SET archived_at=CASE WHEN %s THEN now() END
            WHERE reader_id=%s AND id=%s""",
            (body.archived, reader.account_id, card_id),
        )
        if body.archived:
            conn.execute(
                """
                UPDATE review_schedules SET state='paused',revision=gen_random_uuid(),
                    updated_at=clock_timestamp()
                WHERE reader_id=%s AND card_id=%s AND state='active'
            """,
                (reader.account_id, card_id),
            )
        finish_request(conn, "archiveCard", key, card_id)
    return load_card(card_id, context)


@router.delete("/cards/{card_id}", operation_id="deleteCard", status_code=204)
def delete(card_id: UUID, context: ReaderContext, key: RequestKey):
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    if claim(conn, "deleteCard", key, str(card_id)):
        return
    lock_card(context, card_id)
    conn.execute(
        "UPDATE cards SET deleted_at=now() WHERE reader_id=%s AND id=%s",
        (owner, card_id),
    )
    conn.execute(
        """UPDATE sources s SET deleted_at=now(),invalidated_at=now(),
        searchable=false,cross_book=false,auth_epoch=auth_epoch+1 FROM card_versions v
        WHERE (s.reader_id,s.card_version_id)=(v.reader_id,v.id)
        AND v.reader_id=%s AND v.card_id=%s""",
        (owner, card_id),
    )
    invalidate_drafts(conn, owner, card_id)
    finish_request(conn, "deleteCard", key, card_id)
