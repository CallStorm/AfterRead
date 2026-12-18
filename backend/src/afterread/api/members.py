import hmac
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from afterread.adapters.postgres import RequestMismatch, bind_reader, claim_request, finish_request
from afterread.api.errors import problem_response
from afterread.api.session import (
    ReaderContext, RequestKey, SessionError, clear_cookie, connect, cookie,
)
from afterread.modules.accounts.credentials import hash_password, login_key, recovery_pair
from afterread.modules.accounts.members import can_disable
from afterread.modules.accounts.session import Reader, digest, new_token

router = APIRouter()


class Invite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login_name: str = Field(min_length=1, max_length=80)

    @field_validator("login_name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return login_key(value)


class Invitation(BaseModel):
    invitation_id: UUID
    account_id: UUID
    expires_at: datetime
    invitation_token: str


class Activate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invitation_token: SecretStr = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=12, max_length=1024)
    display_name: str = Field(min_length=1, max_length=80)
    timezone: str = Field(min_length=1, max_length=128)

    @field_validator("display_name")
    @classmethod
    def display(cls, value: str) -> str:
        value = value.strip()
        if not value or not value.isprintable():
            raise ValueError("显示名无效")
        return value

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError("时区无效") from None
        return value


class RecoveryCode(BaseModel):
    model_config = ConfigDict(frozen=True)
    recovery_code: str = Field(repr=False)


class Member(BaseModel):
    account_id: UUID
    login_name: str
    status: Literal["invited", "active", "disabled", "closed"]
    role: Literal["admin", "reader"]
    invitation_id: UUID | None = None
    invitation_expires_at: datetime | None = None


class MemberPage(BaseModel):
    items: list[Member]
    next_cursor: str | None = None


class MemberAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["disable", "enable", "revoke_sessions"]


def require_admin(conn, reader):
    if conn.execute("SELECT role FROM accounts WHERE id = %s", (reader.account_id,)).fetchone() != ("admin",):
        raise SessionError(403, "FORBIDDEN")


def admin_write(request: Request):
    with connect() as conn, conn.transaction():
        reader = bind_reader(conn, cookie(request), touch=False)
        if not reader:
            raise SessionError(401, "SESSION_EXPIRED")
        require_admin(conn, reader)
        if conn.execute("SELECT lock_admin()").fetchone()[0] != reader.account_id:
            raise SessionError(401, "SESSION_EXPIRED")
        yield conn, reader


AdminWrite = Annotated[
    tuple[psycopg.Connection, Reader], Depends(admin_write, scope="function")
]


def member(row) -> Member:
    return Member(account_id=row[0], login_name=row[1], status=row[2], role=row[3],
                  invitation_id=row[4], invitation_expires_at=row[5])


def page_cursor(token: str, last_id: UUID) -> str:
    signature = hmac.digest(token.encode(), b"members:" + last_id.bytes, "sha256")
    return f"{last_id}.{signature.hex()}"


@router.get("/admin/members", operation_id="listMembers", response_model_exclude_none=True)
def list_members(request: Request, context: ReaderContext, cursor: str | None = None,
                 limit: Annotated[int, Query(ge=1, le=100)] = 20) -> MemberPage:
    conn, reader = context
    require_admin(conn, reader)
    token = cookie(request)
    after = None
    if cursor is not None:
        try:
            after = UUID(cursor.split(".", 1)[0])
        except ValueError:
            raise SessionError(422, "INVALID_REQUEST") from None
        if not hmac.compare_digest(cursor.encode(), page_cursor(token, after).encode()):
            raise SessionError(422, "INVALID_REQUEST")
    rows = conn.execute("""
        SELECT * FROM member_directory()
        WHERE %s::uuid IS NULL OR account_id > %s ORDER BY account_id LIMIT %s
    """, (after, after, limit + 1)).fetchall()
    return MemberPage(items=[member(row) for row in rows[:limit]],
                      next_cursor=page_cursor(token, rows[limit - 1][0]) if len(rows) > limit else None)


@router.post("/admin/invitations", operation_id="inviteMember", status_code=201)
def invite_member(body: Invite, context: AdminWrite) -> Invitation:
    conn, _ = context
    token = new_token()
    row = conn.execute("SELECT * FROM issue_invitation(%s, %s)",
                       (body.login_name, digest(token))).fetchone()
    if not row:
        raise SessionError(409, "MEMBER_CONFLICT")
    return Invitation(invitation_id=row[0], account_id=row[1], expires_at=row[2],
                      invitation_token=token)


def repeated(conn, operation, key, target, intent) -> bool:
    try:
        if claim_request(conn, operation, key, digest(intent)):
            return True
    except RequestMismatch:
        raise SessionError(409, "IDEMPOTENCY_MISMATCH") from None
    # A self-disable loses permission to update the key. Reserve the result
    # before applying the change. A rejected operation rolls both back.
    finish_request(conn, operation, key, target)
    return False


@router.delete("/admin/invitations/{invitation_id}", operation_id="revokeInvitation", status_code=204)
def revoke_invitation(invitation_id: UUID, key: RequestKey, context: AdminWrite):
    conn, _ = context
    if repeated(conn, "revokeInvitation", key, invitation_id, f"/admin/invitations/{invitation_id}"):
        return
    if not conn.execute("SELECT revoke_invitation(%s)", (invitation_id,)).fetchone()[0]:
        raise SessionError(409, "INVITATION_INVALID")


@router.post("/activations", operation_id="activateAccount", response_model=RecoveryCode)
def activate_account(body: Activate, request: Request):
    anon = digest(cookie(request))
    host = request.client.host if request.client else "unknown"
    with connect() as conn:
        # Commit throttling independently, before either expensive password hash.
        allowed = conn.execute("SELECT limit_activation(%s, %s)", (anon, host)).fetchone()[0]
        if allowed is None:
            raise SessionError(403, "CSRF_INVALID")
        if not allowed:
            return problem_response(429, "RATE_LIMITED", {"Retry-After": "60"})
        try:
            password = hash_password(body.password.get_secret_value())
        except ValueError:
            raise SessionError(422, "INVALID_REQUEST") from None
        code, recovery = recovery_pair()
        success = conn.execute("""
            SELECT activate_member(%s, %s, %s, %s, %s, %s)
        """, (anon, digest(body.invitation_token.get_secret_value()), password, recovery,
              body.display_name, body.timezone)).fetchone()[0]
        if not success:
            raise SessionError(409, "INVITATION_INVALID")
        return RecoveryCode(recovery_code=code)


@router.post("/admin/members/{member_id}/actions", operation_id="manageMember",
             response_model_exclude_none=True)
def manage_member(member_id: UUID, body: MemberAction, key: RequestKey,
                  context: AdminWrite, response: Response) -> Member:
    conn, reader = context
    intent = f"/admin/members/{member_id}/actions:{body.action}"
    replay = repeated(conn, "manageMember", key, member_id, intent)
    row = conn.execute("SELECT * FROM member_directory() WHERE account_id = %s",
                       (member_id,)).fetchone()
    if not row:
        raise SessionError(404, "RESOURCE_UNAVAILABLE")
    target = member(row)
    if replay:
        return target
    if body.action == "disable" and target.role == "admin":
        count = conn.execute("""
            SELECT count(*) FROM member_directory() WHERE role = 'admin' AND status = 'active'
        """).fetchone()[0]
        if not can_disable(True, count):
            raise SessionError(409, "LAST_ADMIN")
    status = conn.execute("SELECT manage_member(%s, %s)", (member_id, body.action)).fetchone()[0]
    if not status:
        raise SessionError(409, "MEMBER_CONFLICT")
    if reader.account_id == member_id:
        clear_cookie(response)
    target.status = status
    return target
