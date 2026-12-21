from typing import Literal
from uuid import UUID
from fastapi import APIRouter
from pydantic import BaseModel

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import Input, one
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.api.threads import Citation, answer_sources
from afterread.telemetry.details import diagnostics_visible, measurements

router = APIRouter()


class Step(BaseModel):
    stage: str
    elapsed_ms: int
    binding_id: UUID
    in_tokens: int | None = None
    out_tokens: int | None = None
    candidate_count: int | None = None
    selected_count: int | None = None
    truncated: bool | None = None
    error_code: str | None = None


class Details(BaseModel):
    message_id: UUID
    used_source_ids: list[UUID]
    citations: list[Citation]
    diagnostics: Literal["available", "expired", "missing"]
    steps: list[Step] | None = None


class Feedback(Input):
    category: Literal["helpful", "source_error", "irrelevant", "spoiler"]


def answer(context, message_id):
    conn, reader = context
    return one(
        conn,
        """
        SELECT m.ai_run_id,m.state,floor(extract(epoch FROM statement_timestamp()-r.finished_at)) AS age
        FROM messages m JOIN ai_runs r ON (m.reader_id,m.ai_run_id)=(r.reader_id,r.id)
        WHERE m.reader_id=%s AND m.id=%s AND m.speaker='assistant'
        AND m.state!='partial' AND m.purged_at IS NULL
    """,
        (reader.account_id, message_id),
    )


@router.get(
    "/messages/{message_id}/details",
    operation_id="getAnswerDetails",
    response_model_exclude_none=True,
)
def details(message_id: UUID, context: ReaderContext) -> Details:
    row = answer(context, message_id)
    sources, citations = answer_sources(context, message_id, row["ai_run_id"])
    expired = row["age"] is not None and not diagnostics_visible(int(row["age"]))
    steps = [] if expired else measurements(context, row["ai_run_id"])
    return dict(
        message_id=message_id,
        used_source_ids=sources,
        citations=citations,
        diagnostics="expired" if expired else "available" if steps else "missing",
        steps=steps or None,
    )


@router.put(
    "/messages/{message_id}/feedback", operation_id="rateAnswer", status_code=204
)
def rate(message_id: UUID, body: Feedback, context: ReaderContext, key: RequestKey):
    conn, reader = context
    if answer(context, message_id)["state"] != "complete":
        raise SessionError(409, "RESOURCE_UNAVAILABLE")
    if not claim(conn, "rateAnswer", key, f"{message_id}:{body.category}"):
        conn.execute(
            """
            INSERT INTO answer_feedback(reader_id,message_id,category) VALUES(%s,%s,%s)
            ON CONFLICT(reader_id,message_id) DO UPDATE SET category=excluded.category
        """,
            (reader.account_id, message_id, body.category),
        )
        finish_request(conn, "rateAnswer", key, message_id)
