from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from afterread.adapters.postgres import finish_request
from afterread.jobs.dispatch import schedule
from afterread.api.assets import claim, find_asset
from afterread.api.library import Input, Limit, Page, RUN, Text, one, page
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.modules.reading.notes import document_text, note_assets
from afterread.modules.knowledge.confirm import lock_reader
from afterread.modules.reading.sources import revoke_notes

router = APIRouter()
Kind = Literal["initial", "thought", "excerpt", "question", "image"]


class DocumentBlock(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str = Field(min_length=1)


class Document(Input):
    type: Literal["doc"]
    content: list[DocumentBlock] = Field(min_length=1)


class Content(Input):
    doc: Document | None = None
    asset_ids: list[UUID] | None = Field(default=None, min_length=1)
    location: Text | None = None

    @field_validator("asset_ids")
    @classmethod
    def unique(cls, ids):
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate asset")
        return ids


class NoteInput(Content):
    kind: Kind
    think_later: StrictBool
    session_id: UUID | None = None


class NoteRevision(Content):
    base_version_id: UUID


class Flag(Input):
    enabled: StrictBool


class Note(BaseModel):
    kind: Kind
    think_later: bool
    session_id: UUID | None = None
    asset_ids: list[UUID] | None = None
    doc: Document | None = None
    location: str | None = None
    note_id: UUID
    reading_id: UUID
    version_id: UUID
    version_no: int
    source_id: UUID
    created_at: datetime


NOTE = """
    SELECT n.id AS note_id,n.run_id AS reading_id,n.kind,n.think_later,n.session_id,
        v.id AS version_id,v.version_no,v.doc,v.location,v.created_at,s.id AS source_id,
        (SELECT array_agg(a.asset_id ORDER BY l.position) FROM source_links l
         JOIN sources a ON (a.reader_id,a.id)=(l.reader_id,l.basis_id)
         WHERE (l.reader_id,l.derived_id)=(s.reader_id,s.id) AND l.relation='attachment'
            AND a.deleted_at IS NULL AND a.invalidated_at IS NULL) AS asset_ids
    FROM notes n JOIN note_versions v ON (v.reader_id,v.note_id)=(n.reader_id,n.id)
    JOIN sources s ON (s.reader_id,s.note_version_id)=(v.reader_id,v.id)
    WHERE n.reader_id=%s AND n.deleted_at IS NULL AND v.purged_at IS NULL
        AND s.deleted_at IS NULL AND s.invalidated_at IS NULL
"""
CURRENT = """ AND v.version_no=(SELECT max(latest.version_no) FROM note_versions latest
    WHERE (latest.reader_id,latest.note_id)=(n.reader_id,n.id))"""


@router.get("/notes", operation_id="listNotes", response_model_exclude_none=True)
def list_notes(
    request: Request,
    context: ReaderContext,
    reading_id: UUID | None = None,
    think_later: bool | None = None,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Note]:
    conn, reader = context
    sql = (
        NOTE
        + CURRENT
        + " AND (%s::uuid IS NULL OR n.run_id=%s) AND (%s::boolean IS NULL OR n.think_later=%s)"
    )
    return page(
        conn,
        request,
        cursor,
        limit,
        sql,
        (reader.account_id, reading_id, reading_id, think_later, think_later),
        "v.created_at,n.id",
        ("created_at", "note_id"),
    )


@router.get("/notes/{note_id}", operation_id="getNote", response_model_exclude_none=True)
def get_note(note_id: UUID, context: ReaderContext) -> Note:
    conn, reader = context
    return one(conn, NOTE + CURRENT + " AND n.id=%s", (reader.account_id, note_id))


@router.get(
    "/notes/{note_id}/versions", operation_id="listNoteVersions", response_model_exclude_none=True
)
def versions(
    note_id: UUID,
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Note]:
    conn, reader = context
    get_note(note_id, context)
    return page(
        conn,
        request,
        cursor,
        limit,
        NOTE + " AND n.id=%s",
        (reader.account_id, note_id),
        "v.version_no",
        ("version_no",),
    )


def lock_note(context, note_id):
    conn, reader = context
    one(
        conn,
        "SELECT id FROM notes WHERE reader_id=%s AND id=%s AND deleted_at IS NULL FOR UPDATE",
        (reader.account_id, note_id),
    )
    return get_note(note_id, context)


def save(context, key, target, body):
    conn, reader = context
    owner = reader.account_id
    creating = isinstance(body, NoteInput)
    operation = "createNote" if creating else "reviseNote"
    prior = claim(conn, operation, key, f"{target}:{body.model_dump_json()}")
    if prior:
        return one(conn, NOTE + " AND v.id=%s", (owner, prior))

    doc = body.doc.model_dump() if body.doc else None
    requested = [str(a) for a in body.asset_ids or []]
    try:
        text = document_text(doc, requested) if doc is not None else ""
        ids = note_assets(text, requested)
    except ValueError as exc:
        raise SessionError(422, str(exc)) from None
    if creating:
        run = one(conn, RUN + " AND id=%s FOR SHARE", (owner, target))
        if run["state"] != "reading":
            raise SessionError(409, "READING_INACTIVE")
        if body.session_id:
            one(
                conn,
                "SELECT id FROM reading_sessions WHERE reader_id=%s AND run_id=%s AND id=%s",
                (owner, target, body.session_id),
            )
        kind = body.kind
        number = 1
    else:
        old = lock_note(context, target)
        if old["version_id"] != body.base_version_id:
            raise SessionError(409, "REVISION_CONFLICT")
        kind = old["kind"]
        number = old["version_no"] + 1
    if kind == "initial" and not text:
        raise SessionError(422, "EMPTY_NOTE")

    links = {}
    for aid in sorted(ids):
        asset, _ = find_asset(conn, owner, aid, lock=True)
        if asset.state != "ready" or asset.kind != "page":
            raise SessionError(409, "ASSET_NOT_READY")
        links[aid] = asset.source_id

    if creating:
        (note_id,) = conn.execute(
            """
            INSERT INTO notes(reader_id,run_id,session_id,kind,think_later)
            VALUES (%s,%s,%s,%s,%s) RETURNING id
        """,
            (owner, target, body.session_id, kind, body.think_later),
        ).fetchone()
    else:
        note_id = target
        conn.execute(
            """UPDATE sources SET searchable=false,cross_book=false,auth_epoch=auth_epoch+1
            WHERE reader_id=%s AND id=%s""",
            (owner, old["source_id"]),
        )
    (version,) = conn.execute(
        """
        INSERT INTO note_versions(reader_id,note_id,version_no,doc,plain_text,location)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING id
    """,
        (
            owner,
            note_id,
            number,
            Jsonb(doc) if doc else None,
            text or None,
            Jsonb(body.location) if body.location else None,
        ),
    ).fetchone()
    (source,) = conn.execute(
        "INSERT INTO sources(reader_id,note_version_id) VALUES (%s,%s) RETURNING id",
        (owner, version),
    ).fetchone()
    for position, aid in enumerate(ids):
        conn.execute(
            """INSERT INTO source_links(reader_id,derived_id,basis_id,relation,position)
            VALUES (%s,%s,%s,'attachment',%s)""",
            (owner, source, links[aid], position),
        )
        schedule(conn, owner, links[aid], "thumbnail")
    finish_request(conn, operation, key, version)
    return get_note(note_id, context)


@router.post(
    "/readings/{reading_id}/notes",
    operation_id="createNote",
    status_code=201,
    response_model_exclude_none=True,
)
def create(reading_id: UUID, body: NoteInput, context: ReaderContext, key: RequestKey) -> Note:
    return save(context, key, reading_id, body)


@router.post(
    "/notes/{note_id}/versions",
    operation_id="reviseNote",
    status_code=201,
    response_model_exclude_none=True,
)
def revise(note_id: UUID, body: NoteRevision, context: ReaderContext, key: RequestKey) -> Note:
    return save(context, key, note_id, body)


@router.put(
    "/notes/{note_id}/think-later", operation_id="setThinkLater", response_model_exclude_none=True
)
def toggle(note_id: UUID, body: Flag, context: ReaderContext, key: RequestKey) -> Note:
    conn, reader = context
    if not claim(conn, "setThinkLater", key, f"{note_id}:{body.enabled}"):
        lock_note(context, note_id)
        conn.execute(
            "UPDATE notes SET think_later=%s WHERE reader_id=%s AND id=%s",
            (body.enabled, reader.account_id, note_id),
        )
        finish_request(conn, "setThinkLater", key, note_id)
    return get_note(note_id, context)


@router.delete("/notes/{note_id}", operation_id="deleteNote", status_code=204)
def remove(note_id: UUID, context: ReaderContext, key: RequestKey):
    conn, reader = context
    lock_reader(conn, reader.account_id)
    if not claim(conn, "deleteNote", key, str(note_id)):
        lock_note(context, note_id)
        revoke_notes(conn, reader.account_id, note_id=note_id)
        finish_request(conn, "deleteNote", key, note_id)
