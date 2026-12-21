import json
from uuid import UUID
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, StrictBool
from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import Input, Limit, Page, Text, one, page
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.api.drafts import ProfileIdea
from afterread.api.grants import revoke_outputs
from afterread.api.threads import Scenario
from afterread.companion.prompts import SYSTEM
from afterread.modules.knowledge.confirm import lock_reader, invalidate_drafts

router = APIRouter()


class Item(BaseModel):
    item_id: UUID
    version_id: UUID
    source_id: UUID
    version_no: int
    disabled: bool
    content: ProfileIdea


class Status(Input):
    base_version_id: UUID
    disabled: StrictBool


# Do not reveal personalized hints while a closed-book exercise is open.
PROFILE = """
    SELECT v.item_id,v.id AS version_id,s.id AS source_id,v.version_no,i.disabled,v.content
    FROM profile_items i JOIN profile_versions v ON (v.reader_id,v.item_id)=(i.reader_id,i.id)
    JOIN sources s ON (s.reader_id,s.profile_version_id)=(v.reader_id,v.id)
    WHERE i.reader_id=%s AND NOT EXISTS(SELECT FROM review_attempts a
        WHERE a.reader_id=i.reader_id AND a.answered_at IS NULL AND a.left_at IS NULL)
      AND i.deleted_at IS NULL AND v.content IS NOT NULL
      AND s.invalidated_at IS NULL AND s.deleted_at IS NULL
      AND NOT EXISTS(SELECT FROM source_links l JOIN sources evidence
        ON (evidence.reader_id,evidence.id)=(l.reader_id,l.basis_id)
        WHERE (l.reader_id,l.derived_id)=(s.reader_id,s.id)
        AND (evidence.deleted_at IS NOT NULL OR evidence.invalidated_at IS NOT NULL))
"""
CURRENT = (
    PROFILE
    + """ AND NOT EXISTS(SELECT FROM profile_versions n WHERE
    (n.reader_id,n.item_id)=(v.reader_id,v.item_id) AND n.version_no>v.version_no)"""
)


@router.get("/profile", operation_id="listProfile", response_model_exclude_none=True)
def profile(
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Item]:
    conn, reader = context
    return page(
        conn,
        request,
        cursor,
        limit,
        CURRENT,
        (reader.account_id,),
        "i.id",
        ("item_id",),
    )


@router.get(
    "/profile/{item_id}/versions",
    operation_id="listProfileVersions",
    response_model_exclude_none=True,
)
def versions(
    item_id: UUID,
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Item]:
    conn, reader = context
    args = reader.account_id, item_id
    one(
        conn,
        "SELECT id FROM profile_items WHERE reader_id=%s AND id=%s AND deleted_at IS NULL",
        args,
    )
    return page(
        conn,
        request,
        cursor,
        limit,
        PROFILE + " AND i.id=%s",
        args,
        "v.version_no",
        ("version_no",),
    )


@router.put(
    "/profile/{item_id}/status",
    operation_id="setProfileStatus",
    response_model_exclude_none=True,
)
def status(
    item_id: UUID, body: Status, context: ReaderContext, key: RequestKey
) -> Item:
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    args = owner, item_id
    query = CURRENT + " AND i.id=%s"
    if not claim(conn, "setProfileStatus", key, f"{item_id}:{body.model_dump_json()}"):
        if one(conn, query, args)["version_id"] != body.base_version_id:
            raise SessionError(409, "REVISION_CONFLICT")
        conn.execute(
            "UPDATE profile_items SET disabled=%s WHERE reader_id=%s AND id=%s",
            (body.disabled, *args),
        )
        finish_request(conn, "setProfileStatus", key, item_id)
    return one(conn, query, args)


@router.delete("/profile/{item_id}", operation_id="deleteProfileItem", status_code=204)
def remove(item_id: UUID, context: ReaderContext, key: RequestKey):
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    if claim(conn, "deleteProfileItem", key, str(item_id)):
        return
    args = owner, item_id
    one(
        conn,
        "UPDATE profile_items SET deleted_at=now(),disabled=true WHERE reader_id=%s AND id=%s AND deleted_at IS NULL RETURNING id",
        args,
    )
    grants = conn.execute(
        """
        WITH RECURSIVE tree(id) AS (
          SELECT s.id FROM sources s JOIN profile_versions v ON (s.reader_id,s.profile_version_id)=(v.reader_id,v.id)
            WHERE v.reader_id=%s AND v.item_id=%s
          UNION SELECT l.derived_id FROM tree t JOIN source_links l ON l.basis_id=t.id
            JOIN sources child ON (child.reader_id,child.id)=(l.reader_id,l.derived_id)
            WHERE l.reader_id=%s AND child.card_version_id IS NULL
        ), removed AS (
          UPDATE sources SET invalidated_at=now(),auth_epoch=auth_epoch+1,searchable=false,cross_book=false
            WHERE reader_id=%s AND id IN (SELECT id FROM tree) RETURNING id
        ) UPDATE content_grants SET revoked_at=now() WHERE reader_id=%s AND source_id IN (SELECT id FROM removed)
          RETURNING id
    """,
        (*args, owner, owner, owner),
    ).fetchall()
    if grants:
        revoke_outputs(conn, owner, [r[0] for r in grants])
    conn.execute(
        """UPDATE drafts SET payload=NULL,state='invalid',revision=gen_random_uuid()
        WHERE reader_id=%s AND kind='profile' AND state IN ('pending','deferred')
        AND payload->>'base_profile_version_id' IN (SELECT id::text FROM profile_versions WHERE reader_id=%s AND item_id=%s)""",
        (owner, *args),
    )
    conn.execute(
        "UPDATE profile_versions SET content=NULL WHERE reader_id=%s AND item_id=%s",
        args,
    )
    invalidate_drafts(conn, owner)
    finish_request(conn, "deleteProfileItem", key, item_id)


class Prompt(BaseModel):
    scenario: Scenario
    template: str
    revision: str
    prompt_version_id: UUID | None = None
    origin: Literal["system", "personal"]


class Reset(Input):
    scenario: Scenario
    expected_revision: Text


class Save(Reset):
    template: Text


PROMPTS = """
    SELECT t.scenario,coalesce(p.template,t.template) AS template,
      coalesce(p.version_no,0)::text AS revision,p.id AS prompt_version_id,
      CASE WHEN p.template IS NULL THEN 'system' ELSE 'personal' END AS origin
    FROM jsonb_each_text(%s::jsonb) t(scenario,template) LEFT JOIN LATERAL (
        SELECT * FROM prompt_versions v WHERE v.reader_id=%s AND v.scenario=t.scenario
        AND deleted_at IS NULL ORDER BY version_no DESC LIMIT 1
    ) p ON true WHERE true
"""


@router.get("/prompts", operation_id="listPrompts", response_model_exclude_none=True)
def prompts(
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Prompt]:
    conn, reader = context
    return page(
        conn,
        request,
        cursor,
        limit,
        PROMPTS,
        (templates(), reader.account_id),
        "t.scenario",
        ("scenario",),
    )


def templates():
    return json.dumps(SYSTEM, ensure_ascii=False)


def append(context, key, body, operation):
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    prior = claim(conn, operation, key, body.model_dump_json())
    if prior:
        row = one(
            conn,
            "SELECT template,version_no FROM prompt_versions WHERE reader_id=%s AND id=%s",
            (owner, prior),
        )
        return Prompt(
            scenario=body.scenario,
            template=row["template"] or SYSTEM[body.scenario],
            revision=str(row["version_no"]),
            origin="personal" if row["template"] else "system",
            prompt_version_id=prior,
        )
    args = templates(), owner, body.scenario
    sql = PROMPTS + " AND t.scenario=%s"
    current = one(conn, sql, args)
    if body.expected_revision != current["revision"]:
        raise SessionError(409, "REVISION_CONFLICT")
    version = conn.execute(
        """
        INSERT INTO prompt_versions(reader_id,scenario,version_no,template) VALUES(%s,%s,%s,%s) RETURNING id
    """,
        (
            owner,
            body.scenario,
            int(current["revision"]) + 1,
            getattr(body, "template", None),
        ),
    ).fetchone()[0]
    finish_request(conn, operation, key, version)
    return one(conn, sql, args)


@router.post(
    "/prompts",
    operation_id="savePrompt",
    status_code=201,
    response_model_exclude_none=True,
)
def save(body: Save, context: ReaderContext, key: RequestKey) -> Prompt:
    return append(context, key, body, "savePrompt")


@router.post(
    "/prompts/reset", operation_id="restorePrompt", response_model_exclude_none=True
)
def reset(body: Reset, context: ReaderContext, key: RequestKey) -> Prompt:
    return append(context, key, body, "restorePrompt")
