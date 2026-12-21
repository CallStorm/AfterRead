from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.library import page
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.jobs.dispatch import deliver
from afterread.jobs.lifecycle import actions
from afterread.modules.knowledge.confirm import lock_reader

router = APIRouter()
Action = Literal["pause", "resume", "cancel", "retry_local", "retry_confirmed"]
State = Literal[
    "queued", "running", "pausing", "paused", "done", "failed", "unknown", "cancelled"
]


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Action
    confirm_possible_charge: bool = False


class Job(BaseModel):
    job_id: UUID
    kind: Literal[
        "recognition", "thumbnail", "summary", "index", "rebuild", "export", "cleanup"
    ]
    state: State
    done_count: int
    total_count: int | None = None
    error_code: str | None = None
    result_source_id: UUID | None = None
    allowed_actions: list[Action]


class JobPage(BaseModel):
    items: list[Job]
    next_cursor: str | None = None


SELECT = """
    SELECT j.id,j.kind,j.state,j.done_count,j.total_count,j.error_code,j.attempts,
        CASE WHEN j.kind='recognition' AND j.state='done' THEN (
            SELECT d.id FROM ocr_versions v JOIN sources d ON (d.reader_id,d.ocr_version_id)=(v.reader_id,v.id)
            WHERE v.reader_id=j.reader_id AND v.ai_run_id=j.ai_run_id AND v.origin='model'
            AND v.purged_at IS NULL AND d.invalidated_at IS NULL AND d.deleted_at IS NULL)
            WHEN j.kind='thumbnail' AND j.state='done' AND s.deleted_at IS NULL
            AND s.invalidated_at IS NULL AND j.source_epoch=s.auth_epoch THEN s.id END AS result_source_id,j.created_at
    FROM jobs j LEFT JOIN sources s ON (s.reader_id,s.id)=(j.reader_id,j.source_id)
    WHERE j.reader_id=%s
"""


def view(row):
    if not row:
        raise SessionError(404, "RESOURCE_UNAVAILABLE")
    job_id, kind, state, done, total, error, attempts, result, _ = row
    return Job(
        job_id=job_id,
        kind=kind,
        state=state,
        done_count=done,
        total_count=total,
        error_code=error,
        result_source_id=result,
        allowed_actions=actions(state, attempts, kind),
    )


@router.get("/jobs", operation_id="listJobs", response_model_exclude_none=True)
def list_jobs(
    context: ReaderContext,
    request: Request,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    state: State | None = None,
) -> JobPage:
    conn, reader = context
    sql = SELECT
    args = (reader.account_id,)
    if state:
        sql += " AND j.state=%s"
        args += (state,)
    result = page(
        conn,
        request,
        cursor,
        limit,
        sql,
        args,
        "j.created_at,j.id",
        ("created_at", "id"),
    )
    return JobPage(
        items=[view(row.values()) for row in result["items"]],
        next_cursor=result.get("next_cursor"),
    )


@router.get("/jobs/{job_id}", operation_id="getJob", response_model_exclude_none=True)
def get_job(job_id: UUID, context: ReaderContext) -> Job:
    conn, reader = context
    return view(
        conn.execute(SELECT + " AND j.id=%s", (reader.account_id, job_id)).fetchone()
    )


@router.post(
    "/jobs/{job_id}/actions",
    status_code=202,
    operation_id="controlJob",
    response_model_exclude_none=True,
)
def control_job(
    job_id: UUID, body: Control, context: ReaderContext, key: RequestKey
) -> Job:
    conn, reader = context
    if claim(conn, "controlJob", key, f"{job_id}:{body.model_dump_json()}"):
        return get_job(job_id, context)
    args = reader.account_id, job_id
    lock_reader(conn, reader.account_id)
    job = view(conn.execute(SELECT + " AND j.id=%s FOR UPDATE OF j", args).fetchone())
    if body.action not in job.allowed_actions:
        raise SessionError(409, "JOB_ACTION_UNAVAILABLE")
    state = {"pause": "paused", "cancel": "cancelled"}.get(body.action, "queued")
    (version,) = conn.execute(
        """UPDATE jobs SET state=%s,version=version+1,error_code=NULL,
        updated_at=now() WHERE reader_id=%s AND id=%s RETURNING version""",
        (state, *args),
    ).fetchone()
    if state == "queued":
        deliver(conn, *args, version, rebuild=job.kind == "rebuild")
    if job.kind == "rebuild" and state == "cancelled":
        conn.execute(
            """UPDATE index_generations SET state='retired' FROM jobs j
            WHERE j.reader_id=%s AND j.id=%s AND (index_generations.reader_id,index_generations.id)=(j.reader_id,j.generation_id)""",
            args,
        )
    if job.kind == "recognition":
        conn.execute(
            """UPDATE ai_runs r SET state='cancelled',finished_at=now(),lease_expires_at=NULL
            FROM jobs j WHERE (r.reader_id,r.id)=(j.reader_id,j.ai_run_id)
            AND j.reader_id=%s AND j.id=%s AND r.state IN ('pending','running')""",
            args,
        )
        conn.execute(
            """UPDATE content_grants g SET revoked_at=now() FROM jobs j
            WHERE (g.reader_id,g.only_run_id)=(j.reader_id,j.ai_run_id)
            AND j.reader_id=%s AND j.id=%s AND g.revoked_at IS NULL""",
            args,
        )
    finish_request(conn, "controlJob", key, job_id)
    return get_job(job_id, context)
