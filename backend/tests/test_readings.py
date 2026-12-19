import os
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from alembic import command

from afterread.adapters.postgres import alembic_config, migrate, reader_transaction
from afterread.cli.bootstrap import bootstrap
from afterread.modules.library.readings import allow_next_reading
from afterread.settings import database_url
from test_members import ACTIVATE, activation, invite, keyed, together
from test_session import COOKIE, ORIGIN, PASSWORD, browser, login, token

BOOKS = "/api/v1/books"
RUNS = "/api/v1/readings/"
SEARCH = "/api/v1/catalog/search"


def test_allow_next_reading():
    assert allow_next_reading(None, None)
    assert not allow_next_reading("r1", None)
    assert allow_next_reading("r1", "r1")
    assert not allow_next_reading(None, "stale")


@pytest.fixture
def library(postgres, monkeypatch, request):
    if request.param:
        command.upgrade(alembic_config(), request.param)
    migrate()
    bootstrap("alice", "甲", PASSWORD)
    monkeypatch.setenv("AFTERREAD_ORIGIN", ORIGIN)
    with browser() as client, psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"], autocommit=True) as db:
        login(client)
        yield client, db


@pytest.mark.parametrize("library", [None], indirect=True)
def test_reading_lifecycle(library):
    a, db = library
    body = {"title": "手记"}
    assert a.post(BOOKS, json=body).status_code == 403
    assert a.post(BOOKS, json=body, headers=token(a)).status_code == 422
    headers = keyed(a)
    book = a.post(BOOKS, json=body, headers=headers).json()
    assert book["wanted"] and a.post(BOOKS, json=body, headers=headers).json() == book
    assert a.post(BOOKS, json={"title": "修改"}, headers=headers).status_code == 409
    assert a.post(BOOKS, json=body, headers=keyed(a)).status_code == 201
    page = a.get(BOOKS + "?limit=1").json()
    cursor = page["next_cursor"]
    assert a.get(BOOKS, params={"cursor": cursor}).json()["items"] != page["items"]
    assert a.get(BOOKS, params={"cursor": cursor, "shelf": "wanted"}).status_code == 422
    path = BOOKS + "/" + book["book_id"]
    runs = path + "/readings"
    assert a.get(runs).json() == {"items": []}

    def start():
        return a.post(runs, json={}, headers=keyed(a))

    first, conflict = together(start, start)
    assert [first.status_code, conflict.status_code] == [201, 409]
    assert "READING_ACTIVE" in conflict.text
    rid = first.json()["reading_id"]
    assert a.get(path).json()["current_reading_id"] == rid
    sessions = RUNS + rid + "/sessions"
    yesterday = datetime.now(timezone(timedelta(hours=8))).replace(
        hour=0, minute=1, second=0, microsecond=0) - timedelta(days=1)
    progress = {"occurred_at": yesterday.isoformat(), "location": "页 7", "progress_pct": 12.5}
    headers = keyed(a)
    saved = a.post(sessions, json=progress, headers=headers)
    assert saved.status_code == 201 and saved.json()["occurred_at"] == progress["occurred_at"]
    assert a.post(sessions, json=progress, headers=headers).json() == saved.json()
    assert a.get(sessions).json()["items"] == [saved.json()]
    assert db.execute("SELECT local_day FROM reading_sessions").fetchall() == [(yesterday.date(),)]
    second = a.post(runs, json={"pause_reading_id": rid}, headers=keyed(a)).json()
    assert second["run_no"] == 2
    assert a.get(RUNS + second["reading_id"] + "/sessions").json()["items"] == []
    assert len(a.get(BOOKS + "?shelf=reading").json()["items"]) == 1
    paused = a.get(RUNS + rid).json()
    assert paused["state"] == "paused"
    assert a.post(sessions, json=progress, headers=keyed(a)).status_code == 409
    assert a.post(sessions, json=progress, headers=headers).json() == saved.json()
    resume = {"expected_revision": paused["revision"], "state": "reading"}
    assert a.post(RUNS + rid + "/state", json=resume, headers=keyed(a)).status_code == 409
    finish = {"expected_revision": second["revision"], "state": "finished"}
    state = RUNS + second["reading_id"] + "/state"
    assert a.post(state, json=finish, headers=keyed(a)).json()["ended_at"]
    assert a.post(state, json=finish, headers=keyed(a)).status_code == 409
    assert a.post(RUNS + rid + "/state", json=resume, headers=keyed(a)).is_success
    with browser() as b:
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        for target in [path, runs, RUNS + rid, sessions]:
            assert b.get(target).status_code == 404
        with psycopg.connect(database_url()) as conn, reader_transaction(conn, b.cookies[COOKIE]):
            for table in ["library_books", "reading_runs", "reading_sessions"]:
                assert not conn.execute(f"SELECT id FROM {table}").fetchall()
    headers = keyed(a)
    assert a.delete(path, headers=headers).status_code == 204
    assert a.delete(path, headers=headers).status_code == 204
    assert a.get(sessions).status_code == 404


@pytest.mark.parametrize("library", ["0201"], indirect=True)
def test_catalog_and_revision(library):
    a, db = library
    db.execute("""
        INSERT INTO catalog_books(title,authors) VALUES ('海','["甲"]'),('山','["乙"]');
        INSERT INTO editions(book_id,isbn13)
            SELECT id, CASE title WHEN '海' THEN '9780000000001' ELSE '9780000000002' END
            FROM catalog_books
    """)

    def search(query):
        return a.post(SEARCH, json={"query": query}, headers=token(a)).json()["items"]

    assert search("海") == search("甲") == search("978-0000000001")
    edition, = search("海")
    book = {"title": "海", "catalog_book_id": edition["catalog_book_id"]}
    added = a.post(BOOKS, json=book, headers=keyed(a)).json()
    assert a.post(BOOKS, json=book, headers=keyed(a)).status_code == 409
    path = BOOKS + "/" + added["book_id"]
    edited = dict(book, title="海洋", archived=True, expected_revision=added["revision"])
    assert a.put(path, json=edited, headers=keyed(a)).json()["archived"]
    assert a.put(path, json=edited, headers=keyed(a)).status_code == 409
    edited.update(archived=False, expected_revision=a.get(path).json()["revision"])
    assert a.put(path, json=edited, headers=keyed(a)).is_success
    for item, code in [(search("山")[0], 404), (edition, 201)]:
        result = a.post(path + "/readings", json={"edition_id": item["edition_id"]}, headers=keyed(a))
        assert result.status_code == code

    cover, = db.execute("""
        INSERT INTO assets(reader_id,kind,object_key,media_type,byte_size,sha256,state)
        SELECT id,'cover','private','image/png',20,repeat('0',64),'ready' FROM accounts RETURNING id
    """).fetchone()
    db.execute("INSERT INTO sources(reader_id,asset_id) SELECT id,%s FROM accounts", (cover,))
    cover_book = a.post(BOOKS, json={"title": "Cover", "cover_asset_id": str(cover)}, headers=keyed(a))
    assert cover_book.status_code == 201
    blocked = a.delete("/api/v1/assets/" + str(cover), headers=keyed(a))
    assert blocked.status_code == 409 and "ASSET_IN_USE" in blocked.text
