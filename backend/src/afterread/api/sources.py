from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, StrictBool

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import Input, Text, one
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.modules.reading.visibility import PROTECTED_SOURCES, require_history

router = APIRouter()


class Source(BaseModel):
    source_id: UUID
    kind: Literal["note_version", "asset", "card_version", "attempt", "practice_event", "message", "ocr_version", "profile_version"]
    entity_id: UUID
    reading_id: UUID | None = None
    note_id: UUID | None = None
    card_id: UUID | None = None
    version_no: int | None = None
    created_at: datetime | None = None
    text: str | None = None
    location: str | None = None
    searchable: bool
    cross_book: bool
    basis_ids: list[UUID]
    revision: str


class Visibility(Input):
    expected_revision: Text
    searchable: StrictBool
    cross_book: StrictBool


SOURCE = """
    SELECT s.id AS source_id, coalesce(r.card_id,k.card_id) AS review_card_id,
        v.note_id,k.card_id,coalesce(v.version_no,k.version_no,o.version_no,p.version_no) AS version_no,
        coalesce(v.created_at,k.confirmed_at,m.created_at,o.created_at,p.created_at) AS created_at,
        CASE WHEN p.id IS NOT NULL THEN 'profile_version'
        WHEN s.ocr_version_id IS NOT NULL THEN 'ocr_version'
        WHEN s.message_id IS NOT NULL THEN 'message'
        WHEN s.event_id IS NOT NULL THEN 'practice_event'
        WHEN s.attempt_id IS NOT NULL THEN 'attempt'
        WHEN s.card_version_id IS NOT NULL THEN 'card_version'
        WHEN s.asset_id IS NULL THEN 'note_version' ELSE 'asset' END AS kind,
        coalesce(s.note_version_id,s.asset_id,s.card_version_id,s.attempt_id,s.event_id,s.message_id,s.ocr_version_id,s.profile_version_id) AS entity_id,
        coalesce(n.run_id,k.run_id,t.run_id,reviewed.run_id) AS reading_id,
        coalesce(v.plain_text,k.plain_text,r.answer,e.text,m.body,o.body,CASE WHEN p.id IS NOT NULL THEN concat_ws(' · ',p.content->>'category',p.content->>'statement',p.content->>'applicable_scope') END) AS text,v.location,s.searchable,s.cross_book,s.auth_epoch::text AS revision,
        ARRAY(SELECT l.basis_id FROM source_links l JOIN sources b
            ON (b.reader_id,b.id)=(l.reader_id,l.basis_id)
            WHERE (l.reader_id,l.derived_id)=(s.reader_id,s.id)
                AND b.invalidated_at IS NULL AND b.deleted_at IS NULL
            GROUP BY l.basis_id ORDER BY min(l.position),l.basis_id) AS basis_ids
    FROM sources s
    LEFT JOIN profile_versions p ON (p.reader_id,p.id)=(s.reader_id,s.profile_version_id)
    LEFT JOIN note_versions v ON (v.reader_id,v.id)=(s.reader_id,s.note_version_id)
    LEFT JOIN notes n ON (n.reader_id,n.id)=(v.reader_id,v.note_id)
    LEFT JOIN card_versions k ON (k.reader_id,k.id)=(s.reader_id,s.card_version_id)
    LEFT JOIN cards c ON (c.reader_id,c.id)=(k.reader_id,k.card_id)
    LEFT JOIN review_attempts r ON (r.reader_id,r.id)=(s.reader_id,s.attempt_id)
    LEFT JOIN card_versions reviewed ON (reviewed.reader_id,reviewed.id)=(r.reader_id,r.card_version_id)
    LEFT JOIN practice_events e ON (e.reader_id,e.id)=(s.reader_id,s.event_id)
    LEFT JOIN assets a ON (a.reader_id,a.id)=(s.reader_id,s.asset_id)
    LEFT JOIN ocr_versions o ON (o.reader_id,o.id)=(s.reader_id,s.ocr_version_id)
    LEFT JOIN messages m ON (m.reader_id,m.id)=(s.reader_id,s.message_id)
    LEFT JOIN threads t ON (t.reader_id,t.id)=(m.reader_id,m.thread_id)
    WHERE s.reader_id=%s AND s.id=%s AND s.invalidated_at IS NULL AND s.deleted_at IS NULL
        AND (p.content IS NOT NULL OR (o.id IS NOT NULL AND o.purged_at IS NULL) OR (m.state='complete' AND m.purged_at IS NULL) OR e.id IS NOT NULL OR r.answered_at IS NOT NULL OR a.state='ready' OR (c.id IS NOT NULL AND c.deleted_at IS NULL AND k.purged_at IS NULL)
             OR (n.id IS NOT NULL AND n.deleted_at IS NULL AND v.purged_at IS NULL))
"""


@router.get("/sources/{source_id}", operation_id="getSource", response_model_exclude_none=True)
def get_source(source_id: UUID, context: ReaderContext) -> Source:
    conn, reader = context
    row = one(conn, SOURCE, (reader.account_id, source_id))
    if row["kind"] in ("profile_version", "message") and conn.execute(
        "SELECT FROM review_attempts WHERE reader_id=%s AND answered_at IS NULL AND left_at IS NULL",
        (reader.account_id,),
    ).fetchone() is not None:
        raise SessionError(409,"ANSWER_REQUIRED")
    if row["kind"] == "ocr_version":
        for basis in row["basis_ids"]:
            if conn.execute(f"SELECT 1 WHERE %s IN ({PROTECTED_SOURCES})",(basis,reader.account_id)).fetchone():
                raise SessionError(409,"ANSWER_REQUIRED")
    if row["review_card_id"]:
        require_history(conn, reader.account_id, row["review_card_id"])
    elif row["kind"] in ("note_version", "asset") and conn.execute(
        f"SELECT 1 WHERE %s IN ({PROTECTED_SOURCES})", (source_id, reader.account_id)
    ).fetchone():
        raise SessionError(409, "ANSWER_REQUIRED")
    return row


@router.put(
    "/sources/{source_id}/visibility",
    operation_id="setSourceVisibility",
    response_model_exclude_none=True,
)
def visibility(
    source_id: UUID, body: Visibility, context: ReaderContext, key: RequestKey
) -> Source:
    conn, reader = context
    if not claim(conn, "setSourceVisibility", key, f"{source_id}:{body.model_dump_json()}"):
        args = reader.account_id, source_id
        row = one(conn, SOURCE + " FOR UPDATE OF s", args)
        if row["revision"] != body.expected_revision:
            raise SessionError(409, "REVISION_CONFLICT")
        conn.execute(
            """UPDATE sources SET searchable=%s,cross_book=%s,auth_epoch=auth_epoch+1
            WHERE reader_id=%s AND id=%s""",
            (body.searchable, body.cross_book, *args),
        )
        finish_request(conn, "setSourceVisibility", key, source_id)
    return get_source(source_id, context)
