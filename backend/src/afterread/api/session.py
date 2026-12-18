import hmac
import os
import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from afterread.adapters.postgres import (
    RequestMismatch, bind_reader, claim_request, finish_request, reader_transaction,
)
from afterread.api.errors import problem_response
from afterread.modules.accounts.credentials import login_candidate, login_key
from afterread.modules.accounts.session import Reader, csrf, device_label, digest, new_token
from afterread.settings import database_url

COOKIE = "__Host-afterread"
LOOPBACK = re.compile(r"https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?")
router = APIRouter()


class SessionError(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login_name: str = Field(min_length=1, max_length=80)
    password: SecretStr = Field(min_length=1, max_length=1024)

    @field_validator("login_name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return login_key(value)


class Account(BaseModel):
    account_id: UUID
    display_name: str
    role: Literal["reader", "admin"]
    timezone: str


class Session(BaseModel):
    csrf_token: str
    account: Account | None = None


class Device(BaseModel):
    session_id: UUID
    current: bool
    last_seen_at: datetime
    label: str | None = None


class DevicePage(BaseModel):
    items: list[Device]
    next_cursor: str | None = None


def cookie(request: Request) -> str:
    token = request.cookies.get(COOKIE, "")
    return token if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) else ""


async def protect(request: Request, response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    host = request.headers.get("host", "")
    expected = f"{request.url.scheme}://{host}"
    configured = os.getenv("AFTERREAD_ORIGIN", "").rstrip("/")
    trusted = (
        expected == configured and expected.startswith("https://")
        if configured else LOOPBACK.fullmatch(expected)
    )
    if not trusted or len(request.headers.getlist("host")) != 1:
        raise SessionError(403, "CSRF_INVALID")
    if request.method != "GET":
        token = cookie(request)
        supplied = request.headers.get("x-csrf-token", "")
        if (request.headers.getlist("origin") != [expected] or not token
                or len(request.headers.getlist("x-csrf-token")) != 1
                or not hmac.compare_digest(csrf(token).encode(), supplied.encode())):
            raise SessionError(403, "CSRF_INVALID")
    if request.method == "DELETE":
        async for chunk in request.stream():
            if chunk:
                raise SessionError(422, "INVALID_REQUEST")
        if request.query_params:
            raise SessionError(422, "INVALID_REQUEST")
    if "reader_id" in request.query_params:
        raise SessionError(422, "INVALID_REQUEST")


def set_cookie(response: Response, token: str) -> None:
    response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="strict", path="/")


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")


def connect():
    url = database_url()
    if not url:
        raise SessionError(503, "NOT_READY")
    return psycopg.connect(url, autocommit=True, connect_timeout=3)


def require_reader(request: Request):
    with connect() as conn, reader_transaction(conn, cookie(request)) as reader:
        if reader is None:
            raise SessionError(401, "SESSION_EXPIRED")
        yield conn, reader


ReaderContext = Annotated[
    tuple[psycopg.Connection, Reader], Depends(require_reader, scope="function")
]
RequestKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def signed_in(conn, reader: Reader, token: str) -> Session:
    row = conn.execute(
        "SELECT display_name, role, timezone FROM accounts WHERE id = %s", (reader.account_id,)
    ).fetchone()
    if not row:
        raise SessionError(401, "SESSION_EXPIRED")
    return Session(csrf_token=csrf(token), account=Account(
        account_id=reader.account_id, display_name=row[0], role=row[1], timezone=row[2]
    ))


@router.get("/session", operation_id="getSession", response_model_exclude_none=True)
def get_session(request: Request, response: Response) -> Session:
    token = cookie(request)
    with connect() as conn:
        if token:
            with reader_transaction(conn, token) as reader:
                if reader:
                    return signed_in(conn, reader, token)
            if conn.execute("SELECT anonymous_session(%s, false)", (digest(token),)).fetchone()[0]:
                return Session(csrf_token=csrf(token))
        token = new_token()
        conn.execute("SELECT anonymous_session(%s, true)", (digest(token),))
        set_cookie(response, token)
        return Session(csrf_token=csrf(token))


@router.post("/session", operation_id="login", response_model=Session)
def login(body: Login, request: Request, response: Response):
    anon = digest(cookie(request))
    token = new_token()
    with connect() as conn, conn.transaction():
        if not conn.execute("SELECT anonymous_session(%s, false)", (anon,)).fetchone()[0]:
            raise SessionError(403, "CSRF_INVALID")
        salt = conn.execute(
            "SELECT login_salt(%s, %s)", (body.login_name, anon)
        ).fetchone()[0]
        if salt is None:
            return problem_response(429, "RATE_LIMITED", {"Retry-After": "60"})
        encoded = login_candidate(body.password.get_secret_value(), salt)
        success = conn.execute(
            "SELECT issue_session(%s, %s, %s, %s, %s)",
            (body.login_name, encoded, anon, digest(token),
             device_label(request.headers.get("user-agent", ""))),
        ).fetchone()[0]
        if not success:
            return problem_response(401, "INVALID_CREDENTIALS")
        reader = bind_reader(conn, token)
        if not reader:
            raise SessionError(401, "SESSION_EXPIRED")
        set_cookie(response, token)
        return signed_in(conn, reader, token)


@router.get("/me/sessions", operation_id="listSessions", response_model_exclude_none=True)
def list_sessions(context: ReaderContext, cursor: UUID | None = None,
                  limit: Annotated[int, Query(ge=1, le=100)] = 20) -> DevicePage:
    conn, reader = context
    args = [reader.account_id, reader.epoch]
    boundary = ""
    if cursor:
        entry = conn.execute("""
            SELECT created_at FROM login_sessions WHERE reader_id = %s AND id = %s
        """, (reader.account_id, cursor)).fetchone()
        if not entry:
            raise SessionError(422, "INVALID_REQUEST")
        boundary = "AND (created_at, id) < (%s, %s)"
        args.extend((entry[0], cursor))
    rows = conn.execute(f"""
        SELECT id, seen_at, device_label FROM login_sessions
        WHERE reader_id = %s AND auth_epoch = %s AND revoked_at IS NULL AND expires_at > now()
        {boundary}
        ORDER BY created_at DESC, id DESC LIMIT %s
    """, [*args, limit + 1]).fetchall()
    return DevicePage(items=[
        Device(session_id=sid, current=sid == reader.session_id, last_seen_at=seen, label=label)
        for sid, seen, label in rows[:limit]
    ], next_cursor=str(rows[limit - 1][0]) if len(rows) > limit else None)


def revoke(conn, reader: Reader, target: UUID, operation: str, response: Response) -> None:
    conn.execute("""
        INSERT INTO audit_events (actor_id, subject_id, operation, outcome)
        VALUES (%s, %s, %s, 'success')
    """, (reader.account_id, reader.account_id, operation))
    result = conn.execute("""
        UPDATE login_sessions SET revoked_at = now()
        WHERE reader_id = %s AND id = %s AND auth_epoch = %s
          AND revoked_at IS NULL AND expires_at > now()
    """, (reader.account_id, target, reader.epoch))
    if not result.rowcount:
        raise SessionError(404, "RESOURCE_UNAVAILABLE")
    if target == reader.session_id:
        clear_cookie(response)


@router.delete("/session", operation_id="logout", status_code=204)
def logout(context: ReaderContext, response: Response):
    conn, reader = context
    revoke(conn, reader, reader.session_id, "logout", response)


@router.delete("/me/sessions/{session_id}", operation_id="revokeSession", status_code=204)
def revoke_session(session_id: UUID, key: RequestKey, context: ReaderContext, response: Response):
    conn, reader = context
    operation = "revokeSession"
    try:
        previous = claim_request(conn, operation, key, digest(f"/me/sessions/{session_id}"))
    except RequestMismatch:
        raise SessionError(409, "IDEMPOTENCY_MISMATCH") from None
    if previous:
        return
    finish_request(conn, operation, key, session_id)
    revoke(conn, reader, session_id, operation, response)
