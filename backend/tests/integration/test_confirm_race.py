import pytest
import test_readings
from test_readings import BOOKS, RUNS
from test_members import ACTIVATE, activation, invite, keyed, together
from test_session import browser, login, token

library = test_readings.library
D = "/api/v1/drafts"
C = "/api/v1/cards"
S = "/api/v1/sources/"
DOC = {
    "type": "doc",
    "content": [{"type": "paragraph", "content": [{"type": "text", "text": "理解"}]}],
}
NEW = {
    "kind": "knowledge",
    "mode": "create",
    "title": "观点",
    "doc": DOC,
    "source_ids": [],
}


def create(a, content=NEW, **fields):
    res = a.post(D, json=dict(content=content, **fields), headers=keyed(a))
    assert res.status_code == 201, res.text
    return res.json()


def confirm(a, d, **changes):
    return a.post(
        D + "/" + d["draft_id"] + "/confirm",
        headers=keyed(a),
        json={"expected_revision": d["revision"], "content": d["content"] | changes},
    )


@pytest.mark.parametrize("library", [None, "0204"], indirect=True)
def test_confirm_race(library):
    a, db = library
    d = create(a)
    path = D + "/" + d["draft_id"]
    assert a.get(C).json()["items"] == []
    with browser() as b:
        login(b)
        first, second = together(lambda: confirm(a, d), lambda: confirm(b, d))
        assert first.status_code == second.status_code == 200, second.text
        receipt = first.json()
        assert receipt == second.json() == a.get(path).json()["receipt"]
        assert confirm(a, d, title="不同").status_code == 409
        card = C + "/" + receipt["entity_id"]
        edit = dict(
            NEW,
            mode="revise",
            target_card_id=receipt["entity_id"],
            base_version_id=receipt["version_id"],
        )
        x, y = create(a, edit), create(b, edit)
        ok, conflict = together(lambda: confirm(a, x), lambda: confirm(b, y))
        assert ok.status_code == 200 and conflict.status_code == 409
        assert conflict.json()["code"] == "CARD_VERSION_CONFLICT"
        pending = a.get(D + "?state=pending").json()["items"]
        assert len(pending) == 1 and pending[0]["content"] == edit
        latest = ok.json()["version_id"]
    assert db.execute("SELECT count(*) FROM card_versions").fetchone() == (2,)
    versions = card + "/versions"
    page = a.get(versions + "?limit=1").json()
    assert page["items"][0]["version_id"] == latest
    assert (
        a.get(versions, params={"cursor": page["next_cursor"]}).json()["items"][0]["version_no"]
        == 1
    )
    assert a.get(versions + "/" + receipt["version_id"]).json()["title"] == "观点"
    source = S + receipt["source_id"]
    assert a.get(source).json()["entity_id"] == receipt["version_id"]
    body = {"base_version_id": latest, "archived": True}
    assert a.put(card + "/archive", json=body, headers=keyed(a)).json()["archived"]
    assert a.get(C).json()["items"] == []
    assert len(a.get(C + "?archived=true").json()["items"]) == 1
    with browser() as b:
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        for target in (path, card, versions, source):
            assert b.get(target).status_code == 404
        assert (
            b.post(
                D,
                json={"content": dict(NEW, source_ids=[receipt["source_id"]])},
                headers=keyed(b),
            ).status_code
            == 404
        )
    assert a.delete(card, headers=keyed(a)).status_code == 204
    for target in (card, source, versions):
        assert a.get(target).status_code == 404
    assert a.get(D + "/" + pending[0]["draft_id"]).json()["state"] == "invalid"


@pytest.mark.parametrize("library", [None], indirect=True)
def test_draft_sources(library):
    a, _ = library
    book = BOOKS + "/" + a.post(BOOKS, json={"title": "书"}, headers=keyed(a)).json()["book_id"]
    run = a.post(book + "/readings", json={}, headers=keyed(a)).json()["reading_id"]
    note = a.post(
        RUNS + run + "/notes",
        json={"kind": "thought", "doc": DOC, "think_later": False},
        headers=keyed(a),
    ).json()
    ids = [note["source_id"]]
    content = dict(NEW, source_ids=ids)
    for bad in (
        dict(content, topics=None),
        dict(content, topics=["a", "a"]),
        dict(content, source_ids=ids * 2),
        dict(content, base_version_id=run),
        dict(content, mode="revise"),
    ):
        assert a.post(D, json={"content": bad}, headers=keyed(a)).status_code == 422
    d = create(a, content, reading_id=run)
    path = D + "/" + d["draft_id"]
    for state in ("deferred", "pending"):
        body = {"expected_revision": d["revision"], "state": state}
        d = a.post(path + "/state", json=body, headers=keyed(a)).json()
        assert d["state"] == state
    body = {
        "expected_revision": d["revision"],
        "content": dict(content, title="新标题"),
    }
    key = keyed(a)
    d = a.put(path, json=body, headers=key).json()
    assert a.put(path, json=body, headers=key).json() == d
    assert a.put(path, json=body, headers=keyed(a)).status_code == 409
    r = confirm(a, d).json()
    assert a.get(S + r["source_id"]).json()["basis_ids"] == ids
    draft = create(a, content)
    assert a.delete("/api/v1/notes/" + note["note_id"], headers=keyed(a)).status_code == 204
    invalid = a.get(D + "/" + draft["draft_id"]).json()
    assert invalid["state"] == "invalid" and "content" not in invalid
    assert a.get(S + ids[0]).status_code == 404
    assert a.get(C + "?reading_id=" + run).json()["items"][0]["current"]["title"] == "新标题"
    scoped = create(a, reading_id=run)
    assert a.delete(book, headers=keyed(a)).status_code == 204
    assert a.get(D + "/" + scoped["draft_id"]).json()["state"] == "invalid"
    assert confirm(a, scoped).status_code == 409


@pytest.mark.parametrize("library", [None], indirect=True)
def test_related_card(library):
    a, db = library
    d = create(a)
    key = keyed(a)
    path = D + "/" + d["draft_id"] + "/confirm"
    body = {"expected_revision": d["revision"], "content": NEW}
    r = a.post(path, json=body, headers=key).json()
    assert a.post(path, json=body, headers=key).json() == r
    assert (
        a.post(path, json=dict(body, content=dict(NEW, title="改")), headers=key).status_code == 409
    )
    other = confirm(a, create(a), related_card_version_id=r["version_id"]).json()
    assert other["entity_id"] != r["entity_id"]
    assert a.get(S + other["source_id"]).json()["basis_ids"] == [r["source_id"]]
    cursor = a.get(C + "?limit=1").json()["next_cursor"]
    assert a.get(C, params={"cursor": cursor, "archived": "true"}).status_code == 422
    assert a.get(C, params={"cursor": cursor}).json()["items"][0]["card_id"] == r["entity_id"]
    revised = create(
        a, dict(NEW, mode="revise", target_card_id=r["entity_id"], base_version_id=r["version_id"])
    )
    assert confirm(a, revised).json()["version_no"] == 2
    assert a.get(S + other["source_id"]).json()["basis_ids"] == [r["source_id"]]
    assert a.get(S + r["source_id"]).json()["entity_id"] == r["version_id"]
    assert a.delete(C + "/" + r["entity_id"], headers=keyed(a)).status_code == 204
    assert a.get(S + r["source_id"]).status_code == 404
    assert a.get(C + "/" + other["entity_id"]).json()["current"]["source_ids"] == [r["source_id"]]
    assert db.execute("SELECT count(*) FROM card_versions WHERE title IS NOT NULL").fetchone() == (
        1,
    )


@pytest.mark.parametrize("library", [None], indirect=True)
def test_revocation_locks_reader_before_request_key(library):
    a, db = library
    # Check the actual lock order in each transaction, without timing a deadlock.
    db.execute("""
        CREATE FUNCTION check_reader_lock() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_locks WHERE pid=pg_backend_pid()
                AND locktype='advisory' AND granted AND classid=301
                AND objid=hashtext(NEW.reader_id::text)::oid) THEN
                RAISE EXCEPTION 'Missing reader lock';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER check_lock BEFORE INSERT ON request_keys
            FOR EACH ROW EXECUTE FUNCTION check_reader_lock();
    """)
    missing = "/00000000-0000-4000-8000-000000000001"
    for collection in ("/api/v1/assets", "/api/v1/notes", BOOKS):
        assert a.delete(collection + missing, headers=keyed(a)).status_code == 404
    body = {"title": "书", "expected_revision": "1", "archived": False}
    assert a.put(BOOKS + missing, json=body, headers=keyed(a)).status_code == 404
