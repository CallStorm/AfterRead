import pytest
import test_assets
import test_readings
from test_enqueue import run_worker_until_completed
from test_members import keyed, ACTIVATE, activation, invite
from test_session import browser, login, token
from afterread.api import notes
from afterread.modules.files.assets import thumbnail

library = test_readings.library
storage = test_assets.storage
JOBS = "/api/v1/jobs"


@pytest.mark.parametrize("library", ["0203"], indirect=True)
def test_restart_and_revoke(library, storage, monkeypatch):
    client, db = library
    s3 = storage[1]()
    book = client.post(
        "/api/v1/books", json={"title": "Test"}, headers=keyed(client)
    ).json()["book_id"]
    run = client.post(
        f"/api/v1/books/{book}/readings", json={}, headers=keyed(client)
    ).json()["reading_id"]
    data = test_assets.picture(size=(720, 960))
    path = test_assets.reserve(client, data)
    asset = test_assets.upload(client, path, data).json()
    assert client.get(JOBS).json() == {"items": []}

    def save():
        return client.post(
            f"/api/v1/readings/{run}/notes",
            json={
                "kind": "thought",
                "think_later": True,
                "asset_ids": [asset["asset_id"]],
            },
            headers=keyed(client),
        )

    with monkeypatch.context() as patch:

        def fail(*args):
            raise RuntimeError("rollback")

        patch.setattr(notes, "finish_request", fail)
        assert save().status_code == 500
    assert not db.execute("SELECT FROM oban.oban_jobs").fetchall()
    assert not db.execute("SELECT FROM jobs").fetchall()
    note = save().json()["note_id"]
    (job,) = client.get(JOBS).json()["items"]
    job_path = JOBS + "/" + job["job_id"]
    assert job["state"] == "queued"
    with browser() as other:
        assert other.post(
            ACTIVATE, json=activation(invite(client)), headers=token(other)
        ).is_success
        login(other, "bob")
        assert other.get(JOBS).json() == {"items": []}
        assert other.get(job_path).status_code == 404
        assert (
            other.post(
                job_path + "/actions", json={"action": "cancel"}, headers=keyed(other)
            ).status_code
            == 404
        )
    headers = keyed(client)
    for _ in range(2):
        assert (
            client.post(
                job_path + "/actions", json={"action": "pause"}, headers=headers
            ).json()["state"]
            == "paused"
        )
    assert (
        client.post(
            job_path + "/actions", json={"action": "resume"}, headers=headers
        ).status_code
        == 409
    )
    assert (
        client.post(
            job_path + "/actions", json={"action": "resume"}, headers=keyed(client)
        ).status_code
        == 202
    )
    (key,) = db.execute(
        "SELECT object_key FROM assets WHERE id=%s", (asset["asset_id"],)
    ).fetchone()
    params = {"Bucket": "afterread", "Key": key + ".thumb"}
    s3.put_object(
        **params, Body=thumbnail(data, "image/png"), Metadata={"first": "yes"}
    )

    def consume():
        delivery, args = db.execute(
            "SELECT id,args FROM oban.oban_jobs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert set(args) == {"reader_id", "job_id", "version"}
        run_worker_until_completed(db, delivery)

    consume()
    assert client.get(job_path).json()["done_count"] == 1
    assert s3.head_object(**params)["Metadata"]["first"] == "yes"
    assert client.get(path + "/content?variant=thumbnail").status_code == 200
    assert db.execute(
        "SELECT count(*) FROM assets WHERE parent_id IS NOT NULL"
    ).fetchone() == (1,)
    assert (
        client.delete("/api/v1/notes/" + note, headers=keyed(client)).status_code == 204
    )
    assert "result_source_id" not in client.get(job_path).json()
    consume()
    assert not s3.list_objects_v2(Bucket="afterread", Prefix=key)["KeyCount"]
    cursor = client.get(JOBS + "?state=done&limit=1").json()["next_cursor"]
    assert client.get(JOBS, params={"cursor": cursor}).status_code == 422
    assert (
        client.get(JOBS, params={"cursor": cursor, "state": "done"}).json()["items"][0][
            "job_id"
        ]
        == job["job_id"]
    )

    # Delete after the worker has decoded the original but before publication.
    from afterread.jobs import thumbnails

    path = test_assets.reserve(client, data)
    asset = test_assets.upload(client, path, data).json()
    note = save().json()["note_id"]
    delivery, args = db.execute("""
        UPDATE oban.oban_jobs SET state='executing' WHERE state='available'
        RETURNING id,args
    """).fetchone()
    job = thumbnails.ImageBatch.new(args)
    job.id = delivery
    prepare = thumbnails.prepare

    def remove_during_decode(*args):
        result = prepare(*args)
        assert (
            client.delete("/api/v1/notes/" + note, headers=keyed(client)).status_code
            == 204
        )
        return result

    monkeypatch.setattr(thumbnails, "prepare", remove_during_decode)
    thumbnails.run_batch(job)
    assert client.get(JOBS + "/" + args["job_id"]).json()["state"] == "cancelled"
    assert not db.execute(
        "SELECT 1 FROM assets WHERE parent_id=%s", (asset["asset_id"],)
    ).fetchall()

    # Reconstruct an old snapshot containing only tombstones and no jobs.
    from alembic import command
    from afterread.adapters.postgres import alembic_config, migrate

    command.downgrade(alembic_config(), "0203")
    db.execute("DELETE FROM oban.oban_jobs")
    migrate()
    assert db.execute("SELECT count(*) FROM jobs WHERE kind='cleanup'").fetchone() == (
        2,
    )
    assert db.execute("SELECT count(*) FROM oban.oban_jobs").fetchone() == (2,)


@pytest.mark.parametrize("library", [None], indirect=True)
def test_shared_cover_retry_cancel_and_suspension(library, monkeypatch):
    from afterread.jobs import thumbnails

    client, db = library
    (cover,) = db.execute("""
        INSERT INTO assets(reader_id,kind,object_key,media_type,byte_size,sha256,state)
        SELECT id,'cover','test','image/png',20,repeat('0',64),'ready' FROM accounts RETURNING id
    """).fetchone()
    db.execute(
        "INSERT INTO sources(reader_id,asset_id) SELECT id,%s FROM accounts", (cover,)
    )

    def add(title):
        return client.post(
            "/api/v1/books",
            json={"title": title, "cover_asset_id": str(cover)},
            headers=keyed(client),
        ).json()

    first, second = add("first"), add("second")
    (job,) = client.get(JOBS).json()["items"]
    path = JOBS + "/" + job["job_id"]

    def act(action):
        return client.post(
            path + "/actions", json={"action": action}, headers=keyed(client)
        )

    def process():
        delivery, args = db.execute("""
            UPDATE oban.oban_jobs SET state='executing' WHERE state='available'
            RETURNING id,args
        """).fetchone()
        work = thumbnails.ImageBatch.new(args)
        work.id = delivery
        thumbnails.run_batch(work)

    monkeypatch.delenv("AFTERREAD_S3_CONFIG", raising=False)
    process()
    assert client.get(path).json()["allowed_actions"] == ["retry_local"]
    assert act("retry_local").status_code == 202
    assert act("cancel").json()["state"] == "cancelled"
    process()
    assert client.get(path).json()["state"] == "cancelled"
    assert (
        client.put(
            "/api/v1/books/" + first["book_id"],
            json={
                "title": "first",
                "expected_revision": first["revision"],
                "archived": False,
            },
            headers=keyed(client),
        ).status_code
        == 200
    )
    asset = "/api/v1/assets/" + str(cover)
    assert client.get(asset).status_code == 200
    assert (
        client.delete(
            "/api/v1/books/" + second["book_id"], headers=keyed(client)
        ).status_code
        == 204
    )
    assert client.get(asset).status_code == 404
    db.execute("UPDATE accounts SET status='disabled'")
    process()
    assert db.execute("SELECT state FROM jobs WHERE kind='cleanup'").fetchone() == (
        "cancelled",
    )
