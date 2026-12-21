from uuid import UUID
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel
from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import Limit, Page, one, page
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.modules.knowledge.confirm import lock_reader

router = APIRouter()


class Recommendation(BaseModel):
    recommendation_id: UUID
    title: str
    reason: str
    rank: int
    catalog_book_id: UUID | None = None
    book_id: UUID | None = None
    decision: Literal["saved", "ignored"] | None = None


@router.get(
    "/recommendations",
    operation_id="listRecommendations",
    response_model_exclude_none=True,
)
def recommendations(
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Recommendation]:
    conn, reader = context
    return page(
        conn,
        request,
        cursor,
        limit,
        """
        SELECT id AS recommendation_id,title,reason,rank,book_id,created_at,ai_run_id,-rank AS ordering,
          CASE WHEN ignored THEN 'ignored' WHEN book_id IS NOT NULL THEN 'saved' END AS decision
        FROM recommendations WHERE reader_id=%s AND EXISTS(
          SELECT FROM messages m JOIN sources s ON (s.reader_id,s.message_id)=(m.reader_id,m.id)
          WHERE (m.reader_id,m.ai_run_id)=(recommendations.reader_id,recommendations.ai_run_id)
          AND m.speaker='assistant' AND m.purged_at IS NULL AND s.invalidated_at IS NULL AND s.deleted_at IS NULL)
    """,
        (reader.account_id,),
        "created_at,ai_run_id,(-rank)",
        ("created_at", "ai_run_id", "ordering"),
    )


@router.post(
    "/recommendations/{recommendation_id}/ignore",
    operation_id="ignoreRecommendation",
    status_code=204,
)
def ignore(recommendation_id: UUID, context: ReaderContext, key: RequestKey):
    conn, reader = context
    args = reader.account_id, recommendation_id
    lock_reader(conn, reader.account_id)
    if not claim(conn, "ignoreRecommendation", key, str(recommendation_id)):
        if one(
            conn,
            "SELECT book_id FROM recommendations WHERE reader_id=%s AND id=%s FOR UPDATE",
            args,
        )["book_id"]:
            raise SessionError(409, "REVISION_CONFLICT")
        conn.execute(
            "UPDATE recommendations SET ignored=true WHERE reader_id=%s AND id=%s", args
        )
        finish_request(conn, "ignoreRecommendation", key, recommendation_id)
