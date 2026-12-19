import hashlib
import json
import os
from contextlib import ExitStack, closing
from io import BytesIO
from uuid import UUID, uuid4

import boto3
import psycopg
import pytest
from alembic import command
from botocore.exceptions import ClientError
from PIL import Image

from afterread.adapters.postgres import alembic_config, migrate, reader_transaction
from afterread.cli.bootstrap import bootstrap
from afterread.modules.files.assets import upload_action
from afterread.settings import database_url
from test_members import ACTIVATE, activation, invite, keyed, together
from test_session import COOKIE, ORIGIN, PASSWORD, browser, login, token

ASSETS = "/api/v1/assets"


def picture(fmt="PNG", size=(24, 32)):
    blob = BytesIO()
    Image.new("RGB", size, "teal").save(blob, format=fmt)
    return blob.getvalue()


def metadata(data, media_type="image/png"):
    return {"kind": "page", "media_type": media_type, "byte_size": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def reserve(client, data, media_type="image/png"):
    response = client.post(ASSETS, json=metadata(data, media_type), headers=keyed(client))
    assert response.status_code == 201, response.text
    return ASSETS + "/" + response.json()["asset_id"]


def upload(client, path, data, media_type="image/png", headers=None):
    return client.put(path + "/content", content=data,
                      headers={**(headers or keyed(client)), "Content-Type": media_type})


@pytest.fixture
def owner(postgres, monkeypatch):
    command.upgrade(alembic_config(), "0103")
    bootstrap("alice", "甲", PASSWORD)
    migrate()
    monkeypatch.setenv("AFTERREAD_ORIGIN", ORIGIN)
    with browser() as client:
        login(client)
        yield client


def test_reservation_ownership_and_idempotency(owner):
    data = picture()
    body = metadata(data)
    headers = keyed(owner)
    assert owner.post(ASSETS, json=body, headers=token(owner)).status_code == 422
    assert owner.post(ASSETS, json=body).status_code == 403
    assert owner.post(ASSETS, json=dict(body, reader_id=str(uuid4())), headers=headers).status_code == 422
    response = owner.post(ASSETS, json=body, headers=headers)
    assert response.status_code == 201
    asset = response.json()
    path = ASSETS + "/" + asset["asset_id"]
    assert asset == dict(body, asset_id=asset["asset_id"], state="pending")
    assert owner.post(ASSETS, json=body, headers=headers).json() == asset
    assert owner.post(ASSETS, json=dict(body, kind="cover"), headers=headers).status_code == 409
    assert owner.get(path).json() == asset
    assert owner.get(path + "/content").status_code == 404
    with browser() as other:
        assert other.get(path).status_code == 401
        assert other.post(ACTIVATE, json=activation(invite(owner)), headers=token(other)).is_success
        login(other, "bob")
        assert other.get(path).status_code == 404
        assert upload(other, path, data).status_code == 404
        assert other.delete(path, headers=keyed(other)).status_code == 404
        with psycopg.connect(database_url()) as conn, reader_transaction(conn, other.cookies[COOKIE]):
            assert not conn.execute("SELECT id FROM assets").fetchall()


def test_rejects_spoofed_and_oversized_images(owner, monkeypatch):
    data = picture()
    path = reserve(owner, data)
    assert upload(owner, path, data[::-1]).status_code == 409
    assert upload(owner, path, data[:-1]).status_code == 409
    assert upload(owner, path, data, "image/jpeg").status_code == 422
    for invalid in [picture("JPEG"), data[:48], b"<svg></svg>"]:
        assert upload(owner, reserve(owner, invalid), invalid).status_code == 422
    monkeypatch.setenv("AFTERREAD_ASSET_MAX_PIXELS", "500")
    assert upload(owner, path, data).status_code == 422
    monkeypatch.setenv("AFTERREAD_ASSET_MAX_BYTES", "32")
    assert owner.post(ASSETS, json=metadata(data), headers=keyed(owner)).status_code == 413
    assert upload(owner, path, data).status_code == 413
    assert owner.get(path).json()["state"] == "pending"


def test_upload_action():
    assert upload_action("ready", True) == "reuse"
    assert upload_action("pending", True) == "upload"
    assert upload_action("ready", False) == "reject"


@pytest.fixture
def storage(postgres, tmp_path, monkeypatch):
    # Only this isolated test project maps the S3 port, never the dev stack.
    override = tmp_path / "storage.yml"
    override.write_text("""
services:
  seaweedfs:
    ports: ["127.0.0.1:0:8333"]
networks:
  storage:
    internal: false
""", encoding="utf8")

    def compose(*args):
        return postgres("-f", str(override), *args)

    assert "seaweedfs" in postgres("config", "--services").splitlines()
    compose("up", "-d", "--wait", "--wait-timeout", "45", "seaweedfs")
    config = tmp_path / "s3.json"
    config.write_text(compose("exec", "-T", "seaweedfs", "cat", "/keys/s3.json"), encoding="utf8")
    key = json.loads(config.read_text())["identities"][0]["credentials"][0]
    monkeypatch.setenv("AFTERREAD_S3_CONFIG", str(config))
    with ExitStack() as stack:
        def reconnect():
            address = compose("port", "seaweedfs", "8333")
            assert address.startswith("127.0.0.1:")
            endpoint = "http://" + address
            monkeypatch.setenv("AFTERREAD_S3_ENDPOINT", endpoint)
            s3 = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1",
                              aws_access_key_id=key["accessKey"], aws_secret_access_key=key["secretKey"])
            return stack.enter_context(closing(s3))

        yield compose, reconnect


def test_storage_is_private_and_retry_never_replaces_bytes(owner, storage):
    from urllib.error import HTTPError
    from urllib.request import urlopen

    compose, reconnect = storage
    s3 = reconnect()
    data = picture(size=(720, 960))
    path = reserve(owner, data)
    asset_id = UUID(path.rsplit("/", 1)[-1])
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"], autocommit=True) as db:
        key, = db.execute("SELECT object_key FROM assets WHERE id = %s", (asset_id,)).fetchone()
    # A process dies after PUT but before committing. The retry must preserve the stored object.
    params = {"Bucket": "afterread", "Key": key}
    s3.put_object(**params, Body=data, Metadata={"first": "yes"})
    with pytest.raises(HTTPError) as denied:
        urlopen(os.environ["AFTERREAD_S3_ENDPOINT"] + "/afterread/" + key, timeout=4)
    assert denied.value.code == 403
    headers = keyed(owner)
    uploaded = upload(owner, path, data, headers=headers)
    assert uploaded.status_code == 200, uploaded.text
    ready = uploaded.json()
    assert UUID(ready["source_id"]) != asset_id
    assert owner.get(path).json() == ready
    assert s3.head_object(**params)["Metadata"]["first"] == "yes"
    original = owner.get(path + "/content")
    assert original.content == data and original.headers["cache-control"] == "no-store"
    preview = owner.get(path + "/content?variant=thumbnail")
    assert preview.status_code == 404  # Unsaved uploads have no background work.
    with browser() as other:
        assert other.post(ACTIVATE, json=activation(invite(owner)), headers=token(other)).is_success
        login(other, "bob")
        for variant in ("original", "thumbnail"):
            assert other.get(path + "/content?variant=" + variant).status_code == 404
    compose("stop", "seaweedfs")
    assert upload(owner, path, data, headers=headers).json() == ready
    assert upload(owner, path, data[::-1], headers=headers).status_code == 409
    assert owner.get(path + "/content").status_code == 503
    second = reserve(owner, data)
    assert upload(owner, second, data).status_code == 503
    assert owner.get(second).json()["state"] == "pending"
    deletion = keyed(owner)
    assert owner.delete(path, headers=deletion).status_code == 503
    compose("up", "-d", "--wait", "--wait-timeout", "45", "seaweedfs")
    s3 = reconnect()
    assert owner.get(path + "/content").status_code == 404
    assert owner.get(path + "/content?variant=thumbnail").status_code == 404
    assert owner.delete(path, headers=deletion).status_code == 204
    assert owner.delete(path, headers=deletion).status_code == 204
    with pytest.raises(ClientError) as missing:
        s3.head_object(**params)
    assert missing.value.response["ResponseMetadata"]["HTTPStatusCode"] == 404
    assert upload(owner, second, data).json()["state"] == "ready"


def test_storage_conflict_and_reference_protection(owner, storage):
    _, reconnect = storage
    s3 = reconnect()
    data = picture("JPEG")
    path = reserve(owner, data, "image/jpeg")
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"], autocommit=True) as db:
        key, = db.execute("SELECT object_key FROM assets WHERE id = %s",
                          (UUID(path.rsplit("/", 1)[-1]),)).fetchone()
        params = {"Bucket": "afterread", "Key": key}
        s3.put_object(**params, Body=b"conflicting object")
        assert upload(owner, path, data, "image/jpeg").status_code == 409
        assert s3.get_object(**params)["Body"].read() == b"conflicting object"
        assert owner.get(path).json()["state"] == "pending"
        assert not db.execute("SELECT FROM sources").fetchall()
        path = reserve(owner, data, "image/jpeg")
        a, b = together(lambda: upload(owner, path, data, "image/jpeg"),
                        lambda: upload(owner, path, data, "image/jpeg"))
        assert a.status_code == b.status_code == 200
        assert a.json()["source_id"] == b.json()["source_id"]
        assert owner.get(path + "/content").content == data
        other = picture("WEBP")
        another = reserve(owner, other, "image/webp")
        derived = upload(owner, another, other, "image/webp").json()
        db.execute("""
            INSERT INTO source_links(reader_id, derived_id, basis_id, relation, position)
            SELECT reader_id, %s, id, 'attachment', 0 FROM sources WHERE id = %s
        """, (UUID(derived["source_id"]), UUID(a.json()["source_id"])))
        assert owner.delete(path, headers=keyed(owner)).status_code == 409
        assert owner.get(path + "/content").content == data
        db.execute("UPDATE sources SET invalidated_at = now() WHERE id = %s",
                   (UUID(derived["source_id"]),))
        assert owner.get(another).status_code == 404
        assert owner.delete(another, headers=keyed(owner)).status_code == 204
