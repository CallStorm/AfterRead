from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel

from afterread.adapters.postgres import finish_request
from afterread.api.assets import find_asset, claim
from afterread.api.jobs import Job, get_job
from afterread.api.library import Input, Limit, Page, Text, page, one
from afterread.api.models import local_choice
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.api.sources import get_source
from afterread.jobs.dispatch import deliver
from afterread.modules.files.recognition import allow_vision
from afterread.modules.knowledge.confirm import lock_reader

router = APIRouter()


class Vision(Input):
    source_id: UUID
    binding_id: UUID
    consent: Literal["once"]


class Correction(Input):
    base_version_id: UUID
    text: Text


class Recognition(BaseModel):
    ocr_version_id: UUID
    asset_id: UUID
    source_id: UUID
    version_no: int
    origin: Literal["model", "correction"]
    text: str


VERSIONS = """SELECT v.id AS ocr_version_id,v.asset_id,s.id AS source_id,v.version_no,v.origin,v.body AS text
    FROM ocr_versions v JOIN sources s ON (v.reader_id,v.id)=(s.reader_id,s.ocr_version_id)
    WHERE v.reader_id=%s AND v.asset_id=%s AND v.purged_at IS NULL AND s.deleted_at IS NULL AND s.invalidated_at IS NULL"""


def original(context, asset_id, lock=False):
    conn, reader = context
    if lock:
        lock_reader(conn, reader.account_id)
    asset, _ = find_asset(conn, reader.account_id, asset_id, lock=lock)
    if asset.kind != "page" or asset.state != "ready":
        raise SessionError(409, "ASSET_NOT_READY")
    get_source(asset.source_id, context)
    return asset


@router.get(
    "/assets/{asset_id}/recognitions",
    operation_id="listRecognitions",
    response_model_exclude_none=True,
)
def versions(
    asset_id: UUID,
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[Recognition]:
    conn, reader = context
    original(context, asset_id)
    return page(
        conn,
        request,
        cursor,
        limit,
        VERSIONS,
        (reader.account_id, asset_id),
        "v.version_no",
        ("version_no",),
    )


@router.post(
    "/assets/{asset_id}/recognitions",
    operation_id="recognizeAsset",
    status_code=202,
    response_model_exclude_none=True,
)
def recognize(
    asset_id: UUID, body: Vision, context: ReaderContext, key: RequestKey
) -> Job:
    conn, reader = context
    owner = reader.account_id
    op = "recognizeAsset"
    if prior := claim(conn, op, key, f"{asset_id}:{body.model_dump_json()}"):
        return get_job(prior, context)
    asset = original(context, asset_id, True)
    model = local_choice(conn, "vision")
    if model.binding_id != body.binding_id or not allow_vision(
        asset.state == "ready",
        str(asset.source_id),
        str(body.source_id),
        model.purpose,
        model.enabled,
    ):
        raise SessionError(409, "MODEL_BINDING_CONFLICT")
    if conn.execute(
        """SELECT 1 FROM jobs WHERE reader_id=%s AND source_id=%s AND kind='recognition'
        AND state IN ('queued','running')""",
        (owner, body.source_id),
    ).fetchone():
        raise SessionError(409, "RUN_ALREADY_STARTED")
    run = conn.execute(
        """INSERT INTO ai_runs(reader_id,scenario,binding_id,state,template_revision)
        VALUES(%s,'recognition',%s,'pending','1') RETURNING id""",
        (owner, model.binding_id),
    ).fetchone()[0]
    conn.execute(
        """WITH granted AS (
        INSERT INTO content_grants(reader_id,source_id,binding_id,only_run_id)
        VALUES(%s,%s,%s,%s) RETURNING reader_id,only_run_id,source_id,id)
        INSERT INTO run_inputs(reader_id,ai_run_id,step_no,source_id,grant_id,delivery)
        SELECT reader_id,only_run_id,1,source_id,id,'pending' FROM granted""",
        (owner, body.source_id, model.binding_id, run),
    )
    job_id, version = conn.execute(
        """INSERT INTO jobs(reader_id,kind,source_id,source_epoch,dedup_key,ai_run_id)
        SELECT reader_id,'recognition',id,auth_epoch,%s,%s FROM sources WHERE reader_id=%s AND id=%s
        RETURNING id,version""",
        (f"recognition:{run}", run, owner, body.source_id),
    ).fetchone()
    deliver(conn, owner, job_id, version, recognition=True)
    finish_request(conn, op, key, job_id)
    return get_job(job_id, context)


@router.post(
    "/assets/{asset_id}/corrections", operation_id="correctRecognition", status_code=201
)
def correct(
    asset_id: UUID, body: Correction, context: ReaderContext, key: RequestKey
) -> Recognition:
    conn, reader = context
    owner = reader.account_id
    op = "correctRecognition"
    target = claim(conn, op, key, f"{asset_id}:{body.model_dump_json()}")
    asset = original(context, asset_id, True)
    args = owner, asset_id
    if not target:
        current = conn.execute(
            """SELECT id,ai_run_id FROM ocr_versions WHERE reader_id=%s AND asset_id=%s
            AND purged_at IS NULL ORDER BY version_no DESC LIMIT 1""",
            args,
        ).fetchone()
        if not current or current[0] != body.base_version_id:
            raise SessionError(409, "REVISION_CONFLICT")
        target = conn.execute(
            """INSERT INTO ocr_versions(reader_id,asset_id,version_no,origin,ai_run_id,body)
            SELECT %s,%s,coalesce(max(version_no),0)+1,'correction',%s,%s FROM ocr_versions
            WHERE reader_id=%s AND asset_id=%s RETURNING id""",
            (*args, current[1], body.text, *args),
        ).fetchone()[0]
        conn.execute(
            """WITH derived AS (INSERT INTO sources(reader_id,ocr_version_id) VALUES(%s,%s) RETURNING id)
            INSERT INTO source_links(reader_id,derived_id,basis_id,relation,position)
            SELECT %s,id,%s,'basis',0 FROM derived""",
            (owner, target, owner, asset.source_id),
        )
        finish_request(conn, op, key, target)
    return one(conn, VERSIONS + " AND v.id=%s", (*args, target))
