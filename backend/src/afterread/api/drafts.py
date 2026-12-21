import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, Field, field_validator

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.cards import lock_card, version
from afterread.api.library import RUN, Input, Limit, Page, Text, one, page
from afterread.api.notes import Document
from afterread.api.practices import practice_links
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.api.sources import SOURCE, get_source
from afterread.modules.accounts.session import digest
from afterread.modules.knowledge.confirm import write_profile, decide_card, lock_reader, write_plan
from afterread.modules.reading.notes import document_text

router = APIRouter()
State = Literal["pending", "deferred", "accepted", "rejected", "invalid"]


class Knowledge(Input):
    kind: Literal["knowledge"]
    title: Text
    doc: Document
    topics: list[Text] | None = None
    review_question: Text | None = None
    change_reason: Text | None = None
    source_ids: list[UUID]

    @field_validator("source_ids", "topics")
    @classmethod
    def unique(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("duplicates")
        return values

    @field_validator("doc")
    @classmethod
    def nonempty(cls, doc):
        if not document_text(doc.model_dump(), []):
            raise ValueError("empty")
        return doc


class NewKnowledge(Knowledge):
    mode: Literal["create"]
    related_card_version_id: UUID | None = None


class RevisedKnowledge(Knowledge):
    mode: Literal["revise"]
    target_card_id: UUID
    base_version_id: UUID


class PracticePlan(Input):
    kind: Literal["practice"]
    plan: Text
    expected_result: Text | None = None
    next_followup_at: AwareDatetime | None = None
    source_ids: list[UUID] = Field(min_length=1)


class ProfileIdea(Input):
    kind: Literal["profile"]
    category: Literal["goal", "background", "preference"]
    statement: Text
    applicable_scope: Text | None = None
    source_ids: list[UUID]
    base_profile_version_id: UUID | None = None


class Create(Input):
    reading_id: UUID | None = None
    content: NewKnowledge | RevisedKnowledge | PracticePlan | ProfileIdea


class Decision(Input):
    expected_revision: Text
    content: NewKnowledge | RevisedKnowledge | PracticePlan | ProfileIdea


class Transition(Input):
    expected_revision: Text
    state: Literal["pending", "deferred", "rejected"]


class Receipt(BaseModel):
    draft_id: UUID
    kind: Literal["knowledge", "practice", "profile"]
    entity_id: UUID
    version_id: UUID
    source_id: UUID
    version_no: int


class Draft(BaseModel):
    draft_id: UUID
    state: State
    revision: str
    reading_id: UUID | None = None
    content: NewKnowledge | RevisedKnowledge | PracticePlan | ProfileIdea | None = None
    receipt: Receipt | None = None


DRAFT = """
    SELECT d.id AS draft_id,d.state,d.revision::text,d.run_id AS reading_id,
       d.payload AS content,d.created_at,d.kind,d.decision_digest,
       CASE WHEN pv.id IS NOT NULL THEN jsonb_build_object(
         'draft_id',d.id,'kind',d.kind,'entity_id',pv.item_id,
         'source_id',s.id,'version_id',pv.id,'version_no',pv.version_no)
       WHEN e.id IS NOT NULL THEN jsonb_build_object(
         'draft_id',d.id,'kind',d.kind,'entity_id',e.practice_id,
         'source_id',s.id,'version_id',e.id,'version_no',e.seq)
       WHEN v.id IS NOT NULL THEN jsonb_build_object(
         'draft_id',d.id,'kind',d.kind,'entity_id',v.card_id,
         'source_id',s.id,'version_id',v.id,'version_no',v.version_no) END AS receipt
    FROM drafts d LEFT JOIN sources s ON (s.reader_id,s.id)=(d.reader_id,d.result_id)
    LEFT JOIN profile_versions pv ON (pv.reader_id,pv.id)=(s.reader_id,s.profile_version_id)
    LEFT JOIN practice_events e ON (e.reader_id,e.id)=(s.reader_id,s.event_id)
    LEFT JOIN card_versions v ON (v.reader_id,v.id)=(s.reader_id,s.card_version_id)
    WHERE d.reader_id=%s
"""


@router.get("/drafts", operation_id="listDrafts", response_model_exclude_none=True)
def drafts(
    request: Request,
    context: ReaderContext,
    reading_id: UUID | None = None,
    state: State | None = None,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Draft]:
    conn, reader = context
    return page(
        conn,
        request,
        cursor,
        limit,
        DRAFT
        + """
        AND (%s::uuid IS NULL OR d.run_id=%s) AND (%s::text IS NULL OR d.state=%s)
    """,
        (reader.account_id, reading_id, reading_id, state, state),
        "d.created_at,d.id",
        ("created_at", "draft_id"),
    )


@router.get("/drafts/{draft_id}", operation_id="getDraft", response_model_exclude_none=True)
def get_draft(draft_id: UUID, context: ReaderContext) -> Draft:
    conn, reader = context
    return one(conn, DRAFT + " AND d.id=%s", (reader.account_id, draft_id))


def canonical(body):
    return json.dumps(body.model_dump(mode="json", exclude_none=True), sort_keys=True)


def lock_draft(context, draft_id):
    conn, reader = context
    return one(conn, DRAFT + " AND d.id=%s FOR UPDATE OF d", (reader.account_id, draft_id))


def check_pending(draft, body):
    if draft["state"] not in ("pending", "deferred"):
        raise SessionError(409, "DRAFT_ALREADY_DECIDED")
    if draft["revision"] != body.expected_revision:
        raise SessionError(409, "REVISION_CONFLICT")
    if isinstance(body, Decision) and draft["kind"] != body.content.kind:
        raise SessionError(422, "INVALID_REQUEST")


def references(context, content):
    conn, reader = context
    owner = reader.account_id
    if isinstance(content, ProfileIdea):
        if len(set(content.source_ids)) != len(content.source_ids):
            raise SessionError(422, "INVALID_REQUEST")
        if content.base_profile_version_id:
            one(conn, "SELECT id FROM profile_versions WHERE reader_id=%s AND id=%s AND content IS NOT NULL", (owner,content.base_profile_version_id))
        for sid in content.source_ids:
            get_source(sid,context)
    if isinstance(content, PracticePlan):
        return practice_links(context, content.source_ids)
    links = [(sid, "basis") for sid in content.source_ids]
    if isinstance(content, NewKnowledge) and content.related_card_version_id:
        related = one(
            conn,
            "SELECT id FROM sources WHERE reader_id=%s AND card_version_id=%s",
            (owner, content.related_card_version_id),
        )
        links.append((related["id"], "related"))
    for sid in sorted({sid for sid, _ in links}):
        one(conn, SOURCE + " FOR SHARE OF s", (owner, sid))
    return links


def save_payload(context, draft_id, content):
    conn, reader = context
    owner = reader.account_id
    target = base = None
    if isinstance(content, RevisedKnowledge):
        target, base = content.target_card_id, content.base_version_id
        version(target, base, context)
    links = references(context, content)
    conn.execute(
        """UPDATE drafts SET payload=%s,target_card_id=%s,base_version_id=%s,
        revision=gen_random_uuid() WHERE reader_id=%s AND id=%s""",
        (
            Jsonb(content.model_dump(mode="json", exclude_none=True)),
            target,
            base,
            owner,
            draft_id,
        ),
    )
    conn.execute(
        "DELETE FROM draft_sources WHERE reader_id=%s AND draft_id=%s",
        (owner, draft_id),
    )
    for sid in {sid for sid, _ in links}:
        conn.execute(
            "INSERT INTO draft_sources(reader_id,draft_id,source_id) VALUES (%s,%s,%s)",
            (owner, draft_id, sid),
        )


@router.post(
    "/drafts",
    operation_id="createDraft",
    status_code=201,
    response_model_exclude_none=True,
)
def create(body: Create, context: ReaderContext, key: RequestKey) -> Draft:
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    prior = claim(conn, "createDraft", key, canonical(body))
    if prior:
        return get_draft(prior, context)
    if body.reading_id:
        one(conn, RUN + " AND id=%s", (owner, body.reading_id))
    (draft_id,) = conn.execute(
        "INSERT INTO drafts(reader_id,kind,run_id) VALUES (%s,%s,%s) RETURNING id",
        (owner, body.content.kind, body.reading_id),
    ).fetchone()
    save_payload(context, draft_id, body.content)
    finish_request(conn, "createDraft", key, draft_id)
    return get_draft(draft_id, context)


@router.put("/drafts/{draft_id}", operation_id="editDraft", response_model_exclude_none=True)
def edit(draft_id: UUID, body: Decision, context: ReaderContext, key: RequestKey) -> Draft:
    conn, reader = context
    lock_reader(conn, reader.account_id)
    if not claim(conn, "editDraft", key, f"{draft_id}:{canonical(body)}"):
        check_pending(lock_draft(context, draft_id), body)
        save_payload(context, draft_id, body.content)
        finish_request(conn, "editDraft", key, draft_id)
    return get_draft(draft_id, context)


@router.post(
    "/drafts/{draft_id}/state",
    operation_id="setDraftState",
    response_model_exclude_none=True,
)
def change(draft_id: UUID, body: Transition, context: ReaderContext, key: RequestKey) -> Draft:
    conn, reader = context
    lock_reader(conn, reader.account_id)
    if not claim(conn, "setDraftState", key, f"{draft_id}:{canonical(body)}"):
        check_pending(lock_draft(context, draft_id), body)
        conn.execute(
            """UPDATE drafts SET state=%s,revision=gen_random_uuid(),
            decided_at=CASE WHEN %s THEN now() END, payload=CASE WHEN %s THEN NULL ELSE payload END
            WHERE reader_id=%s AND id=%s""",
            (
                body.state,
                body.state == "rejected",
                body.state == "rejected",
                reader.account_id,
                draft_id,
            ),
        )
        finish_request(conn, "setDraftState", key, draft_id)
    return get_draft(draft_id, context)


def write_version(context, draft, content):
    conn, reader = context
    owner = reader.account_id
    old = None
    if isinstance(content, RevisedKnowledge):
        old = lock_card(context, content.target_card_id)
    decision = decide_card(
        content.mode,
        str(content.base_version_id) if old else None,
        str(old["version_id"]) if old else None,
    )
    if decision == "conflict":
        raise SessionError(409, "CARD_VERSION_CONFLICT")
    links = references(context, content)
    if decision == "new":
        (card,) = conn.execute(
            "INSERT INTO cards(reader_id) VALUES (%s) RETURNING id", (owner,)
        ).fetchone()
        number = 1
    else:
        card, number = old["card_id"], old["version_no"] + 1
        conn.execute(
            """UPDATE sources SET searchable=false,cross_book=false,auth_epoch=auth_epoch+1
            WHERE reader_id=%s AND id=%s""",
            (owner, old["source_id"]),
        )
    doc = content.doc.model_dump()
    (vid,) = conn.execute(
        """INSERT INTO card_versions(reader_id,card_id,version_no,run_id,title,
        topics,doc,plain_text,review_question,change_reason)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            owner,
            card,
            number,
            draft["reading_id"],
            content.title,
            content.topics,
            Jsonb(doc),
            document_text(doc, []),
            content.review_question,
            content.change_reason,
        ),
    ).fetchone()
    (source,) = conn.execute(
        "INSERT INTO sources(reader_id,card_version_id) VALUES (%s,%s) RETURNING id",
        (owner, vid),
    ).fetchone()
    for pos, (basis, relation) in enumerate(links):
        conn.execute(
            """INSERT INTO source_links(reader_id,derived_id,basis_id,relation,position)
            VALUES (%s,%s,%s,%s,%s)""",
            (owner, source, basis, relation, pos),
        )
    return source


@router.post("/drafts/{draft_id}/confirm", operation_id="confirmDraft")
def confirm(draft_id: UUID, body: Decision, context: ReaderContext, key: RequestKey) -> Receipt:
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    intent = canonical(body)
    prior = claim(conn, "confirmDraft", key, f"{draft_id}:{intent}")
    draft = lock_draft(context, draft_id)
    if prior:
        return draft["receipt"]
    if draft["state"] == "accepted":
        if draft["decision_digest"] != digest(intent):
            raise SessionError(409, "DRAFT_ALREADY_DECIDED")
        source = draft["receipt"]["source_id"]
    else:
        check_pending(draft, body)
        if draft["state"] != "pending":
            raise SessionError(409, "DRAFT_DEFERRED")
        if isinstance(body.content, ProfileIdea):
            source = write_profile(conn,owner,body.content,references(context,body.content))
        elif isinstance(body.content, PracticePlan):
            links = references(context, body.content)
            source = write_plan(conn, owner, body.content, links)
        else:
            source = write_version(context, draft, body.content)
        target = base = None
        if isinstance(body.content, RevisedKnowledge):
            target, base = body.content.target_card_id, body.content.base_version_id
        conn.execute(
            """UPDATE drafts SET state='accepted',decided_at=now(),payload=NULL,
            target_card_id=%s,base_version_id=%s,revision=gen_random_uuid(),result_id=%s,
            decision_digest=%s WHERE reader_id=%s AND id=%s""",
            (target, base, source, digest(intent), owner, draft_id),
        )
    finish_request(conn, "confirmDraft", key, source)
    return get_draft(draft_id, context)["receipt"]
