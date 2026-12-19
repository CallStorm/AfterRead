import psycopg
import pytest
from test_assets import picture, reserve, storage, upload
from test_enqueue import run_worker_until_completed
from test_readings import library

from afterread.settings import database_url


@pytest.mark.parametrize("library", [None], indirect=True)
def test_expire_uncommitted_upload(library, storage):
    client, db = library
    s3 = storage[1]()
    data = picture()
    stale, ready, fresh = [reserve(client, data) for _ in range(3)]
    assert upload(client, ready, data).is_success
    db.execute("UPDATE assets SET created_at=now()-interval '25 hours' WHERE id<>%s",
               (fresh.split("/")[-1],))
    key, = db.execute("SELECT object_key FROM assets WHERE id=%s", (stale.split("/")[-1],)).fetchone()
    # Simulate successful storage PUT followed by a PostgreSQL rollback.
    s3.put_object(Bucket="afterread", Key=key, Body=data)
    with psycopg.connect(database_url(), autocommit=True) as worker:
        with db.transaction():
            db.execute("SELECT FROM assets WHERE object_key=%s FOR UPDATE", (key,))
            assert worker.execute("SELECT expire_uploads()").fetchone() == (0,)
        assert worker.execute("SELECT expire_uploads()").fetchone() == (1,)
        assert worker.execute("SELECT expire_uploads()").fetchone() == (0,)
    assert client.get(stale).status_code == 404
    assert client.get(ready + "/content").content == data
    assert client.get(fresh).json()["state"] == "pending"
    delivery, = db.execute("SELECT id FROM oban.oban_jobs WHERE state='available'").fetchone()
    run_worker_until_completed(db, delivery)
    assert not s3.list_objects_v2(Bucket="afterread", Prefix=key)["KeyCount"]
