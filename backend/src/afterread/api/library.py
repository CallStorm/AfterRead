import hmac
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import (
    AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints,
    field_validator, model_validator,
)

from afterread.adapters.postgres import finish_request
from afterread.jobs.dispatch import schedule
from afterread.api.assets import claim, find_asset
from afterread.api.session import ReaderContext, RequestKey, SessionError, cookie
from afterread.modules.knowledge.confirm import lock_reader
from afterread.modules.reading.sources import has_references, revoke_asset, revoke_notes
from afterread.modules.library.catalog import EDITION_SEARCH, isbn_query
from afterread.modules.library.readings import allow_next_reading

router = APIRouter()
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Limit = Annotated[int, Query(ge=1, le=100)]
State = Literal["reading", "paused", "finished", "stopped"]
Shelf = Literal["all", "wanted", "reading", "paused", "finished", "archived"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def reject_nulls(cls, data):
        if isinstance(data, dict) and None in data.values():
            raise ValueError("omit absent fields")
        return data


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


class Search(Input):
    query: Text
    cursor: Text | None = None
    limit: StrictInt = Field(default=20, ge=1, le=100)


class Edition(BaseModel):
    catalog_book_id: UUID
    edition_id: UUID
    title: str
    authors: list[str]
    isbn13: str | None = None
    publisher: str | None = None
    year: int | None = None


class BookFields(Input):
    title: Text
    authors: list[Text] | None = None
    catalog_book_id: UUID | None = None
    cover_asset_id: UUID | None = None
    goal: Text | None = None


class BookInput(BookFields):
    recommendation_id: UUID | None = None


class ReplaceBook(BookFields):
    expected_revision: Text
    archived: StrictBool


class Book(BaseModel):
    book_id: UUID
    title: str
    authors: list[str] | None = None
    catalog_book_id: UUID | None = None
    cover_asset_id: UUID | None = None
    goal: str | None = None
    wanted: bool
    archived: bool
    current_reading_id: UUID | None = None
    revision: str


class Start(Input):
    goal: Text | None = None
    edition_id: UUID | None = None
    edition_label: Text | None = None
    pause_reading_id: UUID | None = None


class Transition(Input):
    state: State
    expected_revision: Text


class Reading(BaseModel):
    reading_id: UUID
    book_id: UUID
    run_no: int
    state: State
    started_at: datetime
    ended_at: datetime | None = None
    goal: str | None = None
    edition_id: UUID | None = None
    edition_label: str | None = None
    revision: str


class Progress(Input):
    occurred_at: AwareDatetime
    minutes: StrictInt | None = Field(default=None, ge=0, le=2147483647)
    location: Text | None = None
    progress_pct: float | None = Field(default=None, ge=0, le=100, strict=True)

    @field_validator("occurred_at", mode="before")
    @classmethod
    def require_timestamp(cls, value):
        if not isinstance(value, str) or "T" not in value.upper():
            raise ValueError("timestamp required")
        return value


class Footprint(BaseModel):
    session_id: UUID
    reading_id: UUID
    occurred_at: datetime
    minutes: int | None = None
    location: str | None = None
    progress_pct: float | None = None


def one(conn, sql, args):
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(sql, args).fetchone()
    if not row:
        raise SessionError(404, "RESOURCE_UNAVAILABLE")
    return row


def page(conn, request, cursor, limit, sql, args, order, key):
    # Sign the seek position with the session and the complete filter.
    def sign(position):
        payload = repr((request.url.path, args, order, position)).encode()
        return position + "|" + hmac.digest(cookie(request).encode(), payload, "sha256").hex()

    if cursor is not None:
        position = cursor.rsplit("|", 1)[0]
        if not hmac.compare_digest(cursor.encode(), sign(position).encode()):
            raise SessionError(422, "INVALID_REQUEST")
        sql += f" AND ({order}) < (" + ",".join(["%s"] * len(order.split(","))) + ")"
        args += tuple(position.split("|"))
    sort = ", ".join(column + " DESC" for column in order.split(","))
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(sql + f" ORDER BY {sort} LIMIT %s", (*args, limit + 1)).fetchall()
    result = {"items": rows[:limit]}
    if len(rows) > limit:
        result["next_cursor"] = sign("|".join(str(rows[limit - 1][k]) for k in key))
    return result


@router.post("/catalog/search", operation_id="searchEditions", response_model_exclude_none=True)
def search(body: Search, request: Request, context: ReaderContext) -> Page[Edition]:
    conn, _ = context
    return page(conn, request, body.cursor, body.limit, EDITION_SEARCH,
                (body.query, body.query, isbn_query(body.query)), "e.id", ("edition_id",))


BOOK = """
    SELECT b.id AS book_id,b.title,b.authors,b.book_id AS catalog_book_id,b.created_at,
           b.cover_id AS cover_asset_id,b.reading_goal AS goal,b.revision::text,
           b.wanted_at IS NOT NULL AS wanted,b.archived_at IS NOT NULL AS archived,
           active.id AS current_reading_id
    FROM library_books b LEFT JOIN reading_runs active
      ON (active.reader_id,active.library_book_id)=(b.reader_id,b.id)
      AND active.state='reading' AND active.deleted_at IS NULL
    WHERE b.reader_id=%s AND b.deleted_at IS NULL
"""
RUN = """
    SELECT id AS reading_id,library_book_id AS book_id,run_no,state,started_at,ended_at,
           goal,edition_id,edition_label,revision::text
    FROM reading_runs WHERE reader_id=%s AND deleted_at IS NULL
"""
SESSION = """
    SELECT id AS session_id,run_id AS reading_id,occurred_at,offset_seconds,
           minutes,location,progress_pct
    FROM reading_sessions WHERE reader_id=%s AND run_id=%s
"""


@router.get("/books", operation_id="listBooks", response_model_exclude_none=True)
def list_books(request: Request, context: ReaderContext, shelf: Shelf = "all",
               cursor: str | None = None, limit: Limit = 20) -> Page[Book]:
    conn, reader = context
    sql = BOOK + """
        AND (%s='all' OR CASE WHEN b.archived_at IS NOT NULL THEN %s='archived'
             WHEN b.wanted_at IS NOT NULL THEN %s='wanted'
             ELSE EXISTS (SELECT FROM reading_runs r
               WHERE (r.reader_id,r.library_book_id)=(b.reader_id,b.id)
               AND r.deleted_at IS NULL AND r.state=%s) END)
    """
    return page(conn, request, cursor, limit, sql, (reader.account_id, shelf, shelf, shelf, shelf),
                "b.created_at,b.id", ("created_at", "book_id"))


@router.get("/books/{book_id}", operation_id="getBook", response_model_exclude_none=True)
def get_book(book_id: UUID, context: ReaderContext) -> Book:
    conn, reader = context
    return one(conn, BOOK + " AND b.id=%s", (reader.account_id, book_id))


def lock_book(context, book_id):
    conn, reader = context
    one(conn, """SELECT id FROM library_books
        WHERE reader_id=%s AND id=%s AND deleted_at IS NULL FOR UPDATE""",
        (reader.account_id, book_id))
    # Refresh the joined active run after any competing transaction has committed.
    return get_book(book_id, context)


def release_cover(context, cover_id):
    if not cover_id:
        return
    conn, reader = context
    owner = reader.account_id
    asset, _ = find_asset(conn, owner, cover_id, lock=True, allow_deleted=True)
    if asset.source_id and not has_references(conn, owner, cover_id, asset.source_id):
        revoke_asset(conn, owner, cover_id)
        schedule(conn, owner, asset.source_id, "cleanup")


def book_values(context, body):
    conn, reader = context
    if body.cover_asset_id:
        asset, _ = find_asset(conn, reader.account_id, body.cover_asset_id, lock=True)
        if asset.kind != "cover" or asset.state != "ready":
            raise SessionError(404, "RESOURCE_UNAVAILABLE")
        schedule(conn, reader.account_id, asset.source_id, "thumbnail")
    if body.catalog_book_id:
        one(conn, "SELECT id FROM catalog_books WHERE id=%s", (body.catalog_book_id,))
    return (body.title, Jsonb(body.authors) if body.authors is not None else None,
            body.catalog_book_id, body.cover_asset_id, body.goal)


@router.post("/books", operation_id="addBook", status_code=201, response_model_exclude_none=True)
def add_book(body: BookInput, context: ReaderContext, key: RequestKey) -> Book:
    conn, reader = context
    previous = claim(conn, "addBook", key, body.model_dump_json())
    if previous:
        return get_book(previous, context)
    if body.recommendation_id:
        suggestion = one(conn, """SELECT title,ignored,book_id FROM recommendations
            WHERE reader_id=%s AND id=%s FOR UPDATE""", (reader.account_id,body.recommendation_id))
        if suggestion["ignored"] or suggestion["book_id"] or suggestion["title"] != body.title:
            raise SessionError(409, "REVISION_CONFLICT")
    try:
        book_id, = conn.execute("""
            INSERT INTO library_books(reader_id,title,authors,book_id,cover_id,reading_goal,wanted_at)
            VALUES (%s,%s,%s,%s,%s,%s,now()) RETURNING id
        """, (reader.account_id, *book_values(context, body))).fetchone()
    except UniqueViolation:
        raise SessionError(409, "BOOK_ALREADY_ADDED") from None
    if body.recommendation_id:
        conn.execute("UPDATE recommendations SET book_id=%s WHERE reader_id=%s AND id=%s",
                     (book_id,reader.account_id,body.recommendation_id))
    finish_request(conn, "addBook", key, book_id)
    return get_book(book_id, context)


@router.put("/books/{book_id}", operation_id="replaceBook", response_model_exclude_none=True)
def replace_book(book_id: UUID, body: ReplaceBook, context: ReaderContext, key: RequestKey) -> Book:
    conn, reader = context
    lock_reader(conn, reader.account_id)
    if claim(conn, "replaceBook", key, f"{book_id}:{body.model_dump_json()}"):
        return get_book(book_id, context)
    book = lock_book(context, book_id)
    old_cover = book["cover_asset_id"]
    if old_cover and old_cover != body.cover_asset_id:
        # Lock both old and new originals in id order, including concurrent swaps.
        conn.execute("""SELECT id FROM assets WHERE reader_id=%s AND id IN (%s,%s)
            ORDER BY id FOR UPDATE""", (reader.account_id, old_cover, body.cover_asset_id))
    values = book_values(context, body)
    if book["revision"] != body.expected_revision:
        raise SessionError(409, "REVISION_CONFLICT")
    if book["catalog_book_id"] != body.catalog_book_id and conn.execute("""
        SELECT FROM reading_runs WHERE reader_id=%s AND library_book_id=%s
          AND edition_id IS NOT NULL AND deleted_at IS NULL
    """, (reader.account_id, book_id)).fetchone() is not None:
        raise SessionError(409, "EDITION_CONFLICT")
    try:
        conn.execute("""
            UPDATE library_books SET title=%s,authors=%s,book_id=%s,cover_id=%s,reading_goal=%s,
                archived_at=CASE WHEN %s THEN coalesce(archived_at,now()) END,revision=gen_random_uuid()
            WHERE reader_id=%s AND id=%s
        """, (*values, body.archived, reader.account_id, book_id))
    except UniqueViolation:
        raise SessionError(409, "BOOK_ALREADY_ADDED") from None
    if old_cover != body.cover_asset_id:
        release_cover(context, old_cover)
    finish_request(conn, "replaceBook", key, book_id)
    return get_book(book_id, context)


@router.delete("/books/{book_id}", operation_id="removeBook", status_code=204)
def remove_book(book_id: UUID, context: ReaderContext, key: RequestKey):
    conn, reader = context
    lock_reader(conn, reader.account_id)
    if claim(conn, "removeBook", key, str(book_id)):
        return
    book = lock_book(context, book_id)
    args = reader.account_id, book_id
    conn.execute("UPDATE reading_runs SET deleted_at=now() WHERE reader_id=%s AND library_book_id=%s", args)
    revoke_notes(conn, reader.account_id, book_id=book_id)
    conn.execute("UPDATE library_books SET deleted_at=now(),cover_id=NULL WHERE reader_id=%s AND id=%s", args)
    release_cover(context, book["cover_asset_id"])
    finish_request(conn, "removeBook", key, book_id)


@router.get("/books/{book_id}/readings", operation_id="listReadings", response_model_exclude_none=True)
def list_readings(book_id: UUID, request: Request, context: ReaderContext,
                  cursor: str | None = None, limit: Limit = 20) -> Page[Reading]:
    conn, reader = context
    get_book(book_id, context)
    return page(conn, request, cursor, limit, RUN + " AND library_book_id=%s",
                (reader.account_id, book_id), "run_no", ("run_no",))


@router.get("/readings/{reading_id}", operation_id="getReading", response_model_exclude_none=True)
def get_reading(reading_id: UUID, context: ReaderContext) -> Reading:
    conn, reader = context
    return one(conn, RUN + " AND id=%s", (reader.account_id, reading_id))


@router.post("/books/{book_id}/readings", operation_id="startReading", status_code=201,
             response_model_exclude_none=True)
def start_reading(book_id: UUID, body: Start, context: ReaderContext, key: RequestKey) -> Reading:
    conn, reader = context
    previous = claim(conn, "startReading", key, f"{book_id}:{body.model_dump_json()}")
    if previous:
        return get_reading(previous, context)
    book = lock_book(context, book_id)
    active = book["current_reading_id"]
    if not allow_next_reading(active, body.pause_reading_id):
        raise SessionError(409, "READING_ACTIVE")
    if body.edition_id:
        one(conn, "SELECT id FROM editions WHERE id=%s AND book_id=%s",
            (body.edition_id, book["catalog_book_id"]))
    if active:
        conn.execute("""
            UPDATE reading_runs SET state='paused',revision=gen_random_uuid()
            WHERE reader_id=%s AND id=%s
        """, (reader.account_id, active))
    args = reader.account_id, book_id
    reading_id, = conn.execute("""
        INSERT INTO reading_runs(reader_id,library_book_id,edition_id,edition_label,goal,state,run_no)
        SELECT %s,%s,%s,%s,%s,'reading',coalesce(max(run_no),0)+1
        FROM reading_runs WHERE reader_id=%s AND library_book_id=%s RETURNING id
    """, (*args, body.edition_id, body.edition_label, body.goal, *args)).fetchone()
    conn.execute("""
        UPDATE library_books SET wanted_at=NULL,revision=gen_random_uuid()
        WHERE reader_id=%s AND id=%s
    """, args)
    finish_request(conn, "startReading", key, reading_id)
    return get_reading(reading_id, context)


@router.post("/readings/{reading_id}/state", operation_id="transitionReading",
             response_model_exclude_none=True)
def transition(reading_id: UUID, body: Transition, context: ReaderContext, key: RequestKey) -> Reading:
    conn, reader = context
    if claim(conn, "transitionReading", key, f"{reading_id}:{body.model_dump_json()}"):
        return get_reading(reading_id, context)
    book_id = get_reading(reading_id, context)["book_id"]
    book = lock_book(context, book_id)
    run = get_reading(reading_id, context)
    if run["revision"] != body.expected_revision:
        raise SessionError(409, "REVISION_CONFLICT")
    if run["ended_at"] or run["state"] == body.state:
        raise SessionError(409, "INVALID_TRANSITION")
    if body.state == "reading" and book["current_reading_id"]:
        raise SessionError(409, "READING_ACTIVE")
    conn.execute("""
        UPDATE reading_runs SET state=%s,revision=gen_random_uuid(),
            ended_at=CASE WHEN %s THEN clock_timestamp() END WHERE reader_id=%s AND id=%s
    """, (body.state, body.state in ("finished", "stopped"), reader.account_id, reading_id))
    conn.execute("UPDATE library_books SET revision=gen_random_uuid() WHERE reader_id=%s AND id=%s",
                 (reader.account_id, book_id))
    finish_request(conn, "transitionReading", key, reading_id)
    return get_reading(reading_id, context)


def local_time(row):
    zone = timezone(timedelta(seconds=row.pop("offset_seconds")))
    row["occurred_at"] = row["occurred_at"].astimezone(zone)
    return row


@router.get("/readings/{reading_id}/sessions", operation_id="listFootprints",
            response_model_exclude_none=True)
def list_sessions(reading_id: UUID, request: Request, context: ReaderContext,
                  cursor: str | None = None, limit: Limit = 20) -> Page[Footprint]:
    conn, reader = context
    get_reading(reading_id, context)
    result = page(conn, request, cursor, limit, SESSION, (reader.account_id, reading_id),
                  "occurred_at,id", ("occurred_at", "session_id"))
    for row in result["items"]:
        local_time(row)
    return result


@router.post("/readings/{reading_id}/sessions", operation_id="saveProgress", status_code=201,
             response_model_exclude_none=True)
def save_progress(reading_id: UUID, body: Progress, context: ReaderContext, key: RequestKey) -> Footprint:
    conn, reader = context
    session_id = claim(conn, "saveProgress", key, f"{reading_id}:{body.model_dump_json()}")
    args = reader.account_id, reading_id
    run = one(conn, RUN + " AND id=%s FOR SHARE", args)
    if not session_id:
        if run["state"] != "reading":
            raise SessionError(409, "READING_INACTIVE")
        when = body.occurred_at
        session_id, = conn.execute("""
            INSERT INTO reading_sessions(reader_id,run_id,occurred_at,offset_seconds,local_day,
                minutes,location,progress_pct)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id
        """, (*args, when, int(when.utcoffset().total_seconds()), when.date(), body.minutes,
              Jsonb(body.location) if body.location else None, body.progress_pct)).fetchone()
        finish_request(conn, "saveProgress", key, session_id)
    return local_time(one(conn, SESSION + " AND id=%s", (*args, session_id)))
