from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, StrictBool, StrictInt, model_validator

from afterread.adapters import litellm
from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import Input, Limit, Page, Text, one, page
from afterread.api.members import AdminWrite
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.modules.models.bindings import permitted_binding

router = APIRouter()
Purpose = Literal["chat", "vision", "embedding", "rerank"]


class Register(Input):
    purpose: Purpose
    alias: Text = Field(max_length=500, pattern=r"^[^\x00-\x1f]+$")
    recipient: Text = Field(pattern=r"^[^\x00-\x1f]+$")
    dimensions: StrictInt | None = Field(default=None, gt=0, le=2147483647)

    @model_validator(mode="after")
    def vector_shape(self):
        if (self.purpose == "embedding") != (self.dimensions is not None):
            raise ValueError("dimensions required only for embeddings")
        return self


class Status(Input):
    enabled: StrictBool


class Preference(Input):
    purpose: Purpose
    binding_id: UUID | None = None


class Default(Input):
    purpose: Purpose
    binding_id: UUID


class Binding(BaseModel):
    binding_id: UUID
    purpose: Purpose
    alias: str
    recipient: str
    dimensions: int | None
    revision: int
    enabled: bool
    system_default: bool
    personal_override: bool


BINDING = """
    SELECT b.id AS binding_id,b.purpose,b.alias,b.recipient,b.dimensions,b.revision,b.enabled,
           d.id IS NOT NULL AS system_default,p.reader_id IS NOT NULL AS personal_override
    FROM model_bindings b
    LEFT JOIN model_defaults d ON d.binding_id=b.id
    LEFT JOIN model_preferences p ON p.binding_id=b.id AND p.reader_id=current_reader()
    WHERE current_reader() IS NOT NULL
"""


def binding(conn, binding_id):
    return Binding(**one(conn, BINDING + " AND b.id=%s", (binding_id,)))


def verify(item: Register | Binding):
    try:
        resolved = litellm.resolve(item.alias, item.purpose, item.dimensions)
    except litellm.GatewayUnavailable:
        raise SessionError(503, "MODEL_UNAVAILABLE") from None
    except litellm.UnverifiedBinding:
        raise SessionError(409, "MODEL_BINDING_CONFLICT") from None
    revision = item.revision if isinstance(item, Binding) else resolved[2]
    if not permitted_binding((item.purpose, item.recipient, revision), resolved, True):
        raise SessionError(409, "MODEL_BINDING_CONFLICT")
    return revision


def verified_choice(conn, purpose, binding_id):
    item = binding(conn, binding_id)
    if not item.enabled or item.purpose != purpose:
        raise SessionError(409, "MODEL_BINDING_CONFLICT")
    verify(item)
    return item


def default_id(conn, purpose):
    row = conn.execute(
        "SELECT binding_id FROM model_defaults WHERE purpose=%s", (purpose,)
    ).fetchone()
    return row[0] if row else None


def local_choice(conn, purpose: Purpose) -> Binding:
    """Resolve within a reader transaction. Never skip a stale personal override."""
    conn.execute("SELECT pg_advisory_xact_lock_shared(401,1)")
    override = conn.execute(
        """
        SELECT binding_id FROM model_preferences WHERE reader_id=current_reader() AND purpose=%s
    """,
        (purpose,),
    ).fetchone()
    target = override[0] if override else default_id(conn, purpose)
    if not target:
        raise SessionError(409, "MODEL_BINDING_CONFLICT")
    item = binding(conn, target)
    if not item.enabled or item.purpose != purpose:
        raise SessionError(409, "MODEL_BINDING_CONFLICT")
    return item


def resolve_choice(conn, purpose: Purpose) -> Binding:
    item = local_choice(conn, purpose)
    verify(item)
    return item


@router.get("/models", operation_id="listBindings", response_model_exclude_none=True)
def list_bindings(
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Binding]:
    conn, _ = context
    return page(
        conn,
        request,
        cursor,
        limit,
        BINDING
        + """
        AND (b.enabled OR d.id IS NOT NULL OR p.reader_id IS NOT NULL OR
             EXISTS(SELECT FROM accounts WHERE id=current_reader() AND role='admin'))
    """,
        (),
        "b.id",
        ("binding_id",),
    )


@router.post(
    "/admin/model-bindings",
    operation_id="registerBinding",
    status_code=201,
    response_model_exclude_none=True,
)
def register(body: Register, key: RequestKey, context: AdminWrite) -> Binding:
    conn, _ = context
    op = "registerBinding"
    if prior := claim(conn, op, key, body.model_dump_json()):
        return binding(conn, prior)
    revision = verify(body)
    if (
        conn.execute(
            """
        SELECT FROM model_bindings WHERE purpose=%s AND alias=%s AND (enabled OR revision >= %s)
    """,
            (body.purpose, body.alias, revision),
        ).fetchone()
        is not None
    ):
        raise SessionError(409, "MODEL_BINDING_CONFLICT")
    target = conn.execute(
        """
        INSERT INTO model_bindings(purpose,alias,recipient,dimensions,revision)
        VALUES (%s,%s,%s,%s,%s) RETURNING id
    """,
        (body.purpose, body.alias, body.recipient, body.dimensions, revision),
    ).fetchone()[0]
    finish_request(conn, op, key, target)
    return binding(conn, target)


@router.put(
    "/admin/model-bindings/{binding_id}/status",
    operation_id="setBindingStatus",
    response_model_exclude_none=True,
)
def set_status(
    binding_id: UUID, body: Status, key: RequestKey, context: AdminWrite
) -> Binding:
    conn, _ = context
    op = "setBindingStatus"
    if prior := claim(conn, op, key, f"{binding_id}:{body.enabled}"):
        return binding(conn, prior)
    conn.execute("SELECT pg_advisory_xact_lock(401,1)")
    item = binding(conn, binding_id)
    if body.enabled:
        if conn.execute(
            """
            SELECT 1 FROM model_bindings WHERE purpose=%s AND alias=%s AND revision>%s
        """,
            (item.purpose, item.alias, item.revision),
        ).fetchone():
            raise SessionError(409, "MODEL_BINDING_CONFLICT")
        verify(item)
    conn.execute(
        "UPDATE model_bindings SET enabled=%s WHERE id=%s", (body.enabled, binding_id)
    )
    finish_request(conn, op, key, binding_id)
    return binding(conn, binding_id)


@router.put(
    "/admin/model-defaults",
    operation_id="setDefaultBinding",
    response_model_exclude_none=True,
)
def set_default(body: Default, key: RequestKey, context: AdminWrite) -> Binding:
    conn, _ = context
    op = "setDefaultBinding"
    if prior := claim(conn, op, key, body.model_dump_json()):
        return binding(conn, prior)
    conn.execute("SELECT pg_advisory_xact_lock(401,1)")
    if body.purpose == "embedding" and default_id(conn, body.purpose) not in (
        None,
        body.binding_id,
    ):
        raise SessionError(409, "INDEX_REBUILD_REQUIRED")
    verified_choice(conn, body.purpose, body.binding_id)
    conn.execute(
        """
        INSERT INTO model_defaults(purpose,binding_id) VALUES (%s,%s)
        ON CONFLICT(purpose) DO UPDATE SET binding_id=excluded.binding_id
    """,
        (body.purpose, body.binding_id),
    )
    finish_request(conn, op, key, body.binding_id)
    return binding(conn, body.binding_id)


@router.put("/me/model-preferences", operation_id="setModelPreference", status_code=204)
def set_preference(body: Preference, key: RequestKey, context: ReaderContext):
    conn, reader = context
    op = "setModelPreference"
    if claim(conn, op, key, body.model_dump_json()):
        return
    conn.execute("SELECT pg_advisory_xact_lock_shared(401,1)")
    standard = default_id(conn, body.purpose)
    target = body.binding_id or standard
    if body.purpose == "embedding" and target != standard:
        raise SessionError(409, "INDEX_REBUILD_REQUIRED")
    if target:
        verified_choice(conn, body.purpose, target)
    if body.binding_id:
        conn.execute(
            """
            INSERT INTO model_preferences(reader_id,purpose,binding_id) VALUES (%s,%s,%s)
            ON CONFLICT(reader_id,purpose) DO UPDATE SET binding_id=excluded.binding_id
        """,
            (reader.account_id, body.purpose, target),
        )
    else:
        conn.execute(
            "DELETE FROM model_preferences WHERE reader_id=%s AND purpose=%s",
            (reader.account_id, body.purpose),
        )
    finish_request(conn, op, key, target or reader.account_id)
