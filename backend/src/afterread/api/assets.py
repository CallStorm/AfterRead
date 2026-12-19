from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from afterread.adapters.postgres import (
    RequestMismatch, claim_request, finish_request, reader_transaction,
)
from afterread.adapters.s3 import (
    ObjectConflict, StorageUnavailable, put_immutable, read_object, remove_objects, storage,
)
from afterread.api.session import ReaderContext, RequestKey, SessionError, connect, cookie
from afterread.modules.accounts.session import digest
from afterread.modules.files.assets import FORMATS, max_bytes, thumbnail, upload_action

router = APIRouter()
IMAGES = {mime: {"schema": {"type": "string", "format": "binary"}} for mime in FORMATS}


class AssetInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["cover", "page"]
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Asset(AssetInput):
    asset_id: UUID
    state: Literal["pending", "ready", "failed", "deleted"]
    source_id: UUID | None = None


def claim(conn, operation, key, intent):
    try:
        return claim_request(conn, operation, key, digest(intent))
    except RequestMismatch:
        raise SessionError(409, "IDEMPOTENCY_MISMATCH") from None


def find_asset(conn, reader_id, asset_id, *, lock=False, allow_deleted=False):
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute("""
            SELECT id AS asset_id, kind, media_type, byte_size, sha256, state, object_key
            FROM assets WHERE reader_id = %s AND id = %s AND parent_id IS NULL
        """ + (" FOR UPDATE" if lock else ""), (reader_id, asset_id)).fetchone()
        if not row or (row["state"] == "deleted" and not allow_deleted):
            raise SessionError(404, "RESOURCE_UNAVAILABLE")
        key = row.pop("object_key")
        if row["state"] == "ready":
            source = cur.execute("""
                SELECT id FROM sources WHERE reader_id = %s AND asset_id = %s
                AND (%s OR (invalidated_at IS NULL AND deleted_at IS NULL))
            """ + (" FOR UPDATE" if lock else ""), (reader_id, asset_id, allow_deleted)).fetchone()
            if not source:
                raise SessionError(404, "RESOURCE_UNAVAILABLE")
            row["source_id"] = source["id"]
    return Asset(**row), key


@router.post("/assets", operation_id="reserveAsset", status_code=201,
             response_model_exclude_none=True)
def reserve_asset(body: AssetInput, context: ReaderContext, key: RequestKey) -> Asset:
    conn, reader = context
    if body.byte_size > max_bytes():
        raise SessionError(413, "IMAGE_TOO_LARGE")
    previous = claim(conn, "reserveAsset", key, body.model_dump_json())
    if previous:
        return find_asset(conn, reader.account_id, previous)[0]
    asset_id = uuid4()
    conn.execute("""
        INSERT INTO assets (reader_id, id, kind, object_key, media_type, byte_size, sha256, state)
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending')
    """, (reader.account_id, asset_id, body.kind, uuid4().hex,
          body.media_type, body.byte_size, body.sha256))
    finish_request(conn, "reserveAsset", key, asset_id)
    return Asset(**body.model_dump(), asset_id=asset_id, state="pending")


@router.get("/assets/{asset_id}", operation_id="getAsset", response_model_exclude_none=True)
def get_asset(asset_id: UUID, context: ReaderContext) -> Asset:
    conn, reader = context
    return find_asset(conn, reader.account_id, asset_id)[0]


async def bounded_body(request: Request) -> bytes:
    limit = max_bytes()
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise SessionError(413, "IMAGE_TOO_LARGE")
        body.extend(chunk)
    return bytes(body)


@router.put("/assets/{asset_id}/content", operation_id="uploadAsset",
            openapi_extra={"requestBody": {"required": True, "content": IMAGES}},
            response_model_exclude_none=True)
def upload_asset(asset_id: UUID, request: Request, context: ReaderContext, key: RequestKey,
                 data: Annotated[bytes, Depends(bounded_body)]) -> Asset:
    conn, reader = context
    reader_id = reader.account_id
    media_type = request.headers.get("content-type", "").lower()
    checksum = sha256(data).hexdigest()
    claim(conn, "uploadAsset", key, f"/assets/{asset_id}/content:{media_type}:{checksum}")
    asset, obj = find_asset(conn, reader_id, asset_id, lock=True)
    if media_type != asset.media_type:
        raise SessionError(422, "INVALID_IMAGE")
    action = upload_action(asset.state, checksum == asset.sha256 and len(data) == asset.byte_size)
    if action == "reuse":
        finish_request(conn, "uploadAsset", key, asset_id)
        return asset
    if action != "upload":
        raise SessionError(409, "ASSET_CONFLICT")
    try:
        preview = thumbnail(data, media_type)
    except ValueError:
        raise SessionError(422, "INVALID_IMAGE") from None
    preview_hash = sha256(preview).hexdigest()
    try:
        with storage() as client:
            put_immutable(client, obj, data, media_type, checksum)
            put_immutable(client, obj + ".thumb", preview, "image/webp", preview_hash)
    except StorageUnavailable:
        raise SessionError(503, "STORAGE_UNAVAILABLE") from None
    except ObjectConflict:
        raise SessionError(409, "ASSET_CONFLICT") from None
    conn.execute("""
        INSERT INTO assets (reader_id, parent_id, kind, object_key, media_type, byte_size, sha256, state)
        VALUES (%s, %s, 'thumbnail', %s, 'image/webp', %s, %s, 'ready')
    """, (reader_id, asset_id, obj + ".thumb", len(preview), preview_hash))
    conn.execute("""
        UPDATE assets SET state = 'ready' WHERE reader_id = %s AND id = %s
    """, (reader_id, asset_id))
    asset.source_id, = conn.execute("""
        INSERT INTO sources (reader_id, asset_id) VALUES (%s, %s) RETURNING id
    """, (reader_id, asset_id)).fetchone()
    asset.state = "ready"
    finish_request(conn, "uploadAsset", key, asset_id)
    return asset


@router.get("/assets/{asset_id}/content", operation_id="readAsset", response_class=Response,
            responses={200: {"content": IMAGES}})
def read_asset(asset_id: UUID, context: ReaderContext,
               variant: Literal["original", "thumbnail"] = "original") -> Response:
    conn, reader = context
    row = conn.execute("""
        SELECT image.object_key, image.byte_size, image.sha256, image.media_type
        FROM assets a JOIN sources s ON (s.reader_id, s.asset_id) = (a.reader_id, a.id)
        JOIN assets image ON image.reader_id = a.reader_id
            AND CASE WHEN %s THEN image.parent_id = a.id ELSE image.id = a.id END
        WHERE a.reader_id = %s AND a.id = %s AND a.parent_id IS NULL
            AND a.state = 'ready' AND image.state = 'ready'
            AND s.deleted_at IS NULL AND s.invalidated_at IS NULL
        FOR SHARE OF a, s
    """, (variant == "thumbnail", reader.account_id, asset_id)).fetchone()
    if not row:
        raise SessionError(404, "RESOURCE_UNAVAILABLE")
    obj, size, checksum, media_type = row
    try:
        with storage() as client:
            data = read_object(client, obj, size, checksum)
    except (StorageUnavailable, ObjectConflict):
        raise SessionError(503, "STORAGE_UNAVAILABLE") from None
    return Response(data, media_type=media_type,
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def has_references(conn, reader_id, asset: Asset) -> bool:
    return conn.execute("""
        SELECT EXISTS (SELECT FROM source_links WHERE reader_id = %s AND basis_id = %s)
            OR EXISTS (SELECT FROM library_books WHERE reader_id = %s AND cover_id = %s AND deleted_at IS NULL)
    """, (reader_id, asset.source_id, reader_id, asset.asset_id)).fetchone()[0]


@router.delete("/assets/{asset_id}", operation_id="deleteAsset", status_code=204)
def delete_asset(asset_id: UUID, request: Request, key: RequestKey):
    # Commit revocation before attempting external cleanup. The same request can
    # finish cleanup after storage recovers, without reopening either URL.
    with connect() as conn, reader_transaction(conn, cookie(request)) as reader:
        if not reader:
            raise SessionError(401, "SESSION_EXPIRED")
        reader_id = reader.account_id
        claim(conn, "deleteAsset", key, f"/assets/{asset_id}")
        asset, obj = find_asset(conn, reader_id, asset_id, lock=True, allow_deleted=True)
        if asset.state != "deleted":
            if has_references(conn, reader_id, asset):
                raise SessionError(409, "ASSET_IN_USE")
            conn.execute("""
                UPDATE assets SET state = 'deleted', deleted_at = now()
                WHERE reader_id = %s AND (id = %s OR parent_id = %s)
            """, (reader_id, asset_id, asset_id))
            conn.execute("""
                UPDATE sources SET deleted_at = now(), invalidated_at = now(),
                                   auth_epoch = auth_epoch + 1
                WHERE reader_id = %s AND asset_id = %s
            """, (reader_id, asset_id))
        finish_request(conn, "deleteAsset", key, asset_id)
    try:
        with storage() as client:
            remove_objects(client, obj, obj + ".thumb")
    except StorageUnavailable:
        raise SessionError(503, "STORAGE_UNAVAILABLE") from None
