import httpx2
import pytest
import test_readings
from test_readings import BOOKS, RUNS
from test_members import ACTIVATE, activation, invite, keyed
from test_session import browser, login, token
from test_assets import reserve, picture
from afterread.modules.reading.notes import document_text, note_assets


library = test_readings.library


def test_note_assets():
    assert note_assets("", ["A"]) == ("A",)
    assert note_assets("疑问", ["A", "B", "A"]) == ("A", "B")


@pytest.mark.parametrize("library", [None, "0202"], indirect=True)
def test_capture(library, monkeypatch):
    gateway_calls = []

    def reject_outbound(transport, request):
        gateway_calls.append(request.method)
        raise AssertionError("Unexpected outbound request during note capture")

    # TestClient uses its own in-process ASGI transport.
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", reject_outbound)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", reject_outbound)
    a, db = library
    book = BOOKS + "/" + a.post(BOOKS, json={"title": "书"}, headers=keyed(a)).json()["book_id"]
    run = a.post(book + "/readings", json={}, headers=keyed(a)).json()["reading_id"]
    create = RUNS + run + "/notes"
    notes = "/api/v1/notes"
    sources = "/api/v1/sources/"
    assert a.get(notes).json() == {"items": []}

    def post(**kwargs):
        return a.post(
            create, json={"kind": "thought", "think_later": True, **kwargs}, headers=keyed(a)
        )

    def asset():
        aid = reserve(a, picture()).split("/")[-1]
        db.execute(
            """INSERT INTO sources(reader_id,asset_id)
            SELECT reader_id,id FROM assets WHERE id=%s""",
            (aid,),
        )
        db.execute("UPDATE assets SET state='ready' WHERE id=%s", (aid,))
        return aid

    x, y = asset(), asset()
    pending = reserve(a, picture()).split("/")[-1]
    assert post(asset_ids=[pending]).status_code == 409
    assert post(kind="initial", asset_ids=[x]).status_code == 422
    assert post(asset_ids=[x, x]).status_code == 422
    assert post().status_code == 422
    for node in (
        {"type": "script"},
        {"type": "paragraph", "attrs": {"url": "bad"}},
        {"type": "image", "attrs": {"asset_id": y}},
    ):
        assert post(doc={"type": "doc", "content": [node]}, asset_ids=[x]).status_code == 422
    assert a.get(notes).json() == {"items": []}
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "heading",
                "attrs": {"level": 2},
                "content": [{"type": "text", "text": "书", "marks": [{"type": "bold"}]}],
            }
        ],
    }
    res = post(doc=doc, asset_ids=[x], location="P2")
    assert res.status_code == 201, res.text
    first = res.json()
    path = notes + "/" + first["note_id"]
    src = sources + first["source_id"]
    origin = a.get(src).json()
    assert origin["text"] == "书" and origin["location"] == "P2"
    assert a.get(sources + origin["basis_ids"][0]).json()["entity_id"] == x
    visibility = {"expected_revision": origin["revision"], "searchable": True, "cross_book": True}
    changed = a.put(src + "/visibility", json=visibility, headers=keyed(a)).json()
    assert changed["cross_book"] and changed["revision"] != origin["revision"]
    assert a.put(src + "/visibility", json=visibility, headers=keyed(a)).status_code == 409
    with browser() as b:
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        for target in (path, path + "/versions", src):
            assert b.get(target).status_code == 404
        assert b.get(notes).json() == {"items": []}
        b_run = b.post(BOOKS, json={"title": "B"}, headers=keyed(b)).json()["book_id"]
        other = b.post(BOOKS + "/" + b_run + "/readings", json={}, headers=keyed(b)).json()[
            "reading_id"
        ]
        assert (
            b.post(
                RUNS + other + "/notes",
                json={"kind": "image", "think_later": False, "asset_ids": [x]},
                headers=keyed(b),
            ).status_code
            == 404
        )
    versions = path + "/versions"
    edit = {"base_version_id": first["version_id"], "asset_ids": [y, x], "doc": doc}
    key = keyed(a)
    second = a.post(versions, json=edit, headers=key).json()
    assert second["asset_ids"] == [y, x] and second["version_no"] == 2
    assert a.post(versions, json=edit, headers=key).json() == second
    assert a.post(versions, json=edit, headers=keyed(a)).status_code == 409
    assert a.get(src).json()["entity_id"] == first["version_id"]
    assert not a.get(src).json()["searchable"]
    assert a.get(path).json() == second
    assert a.get(notes, params={"reading_id": run, "think_later": True}).json()["items"] == [second]
    assert (
        a.put(path + "/think-later", json={"enabled": False}, headers=keyed(a)).status_code == 200
    )
    assert not a.get(notes + "?think_later=true").json()["items"]
    page = a.get(versions + "?limit=1").json()
    assert a.get(versions, params={"cursor": page["next_cursor"]}).json()["items"][0][
        "asset_ids"
    ] == [x]
    assert len(a.get(versions).json()["items"]) == 2
    assert gateway_calls == []
    embedded = {"type": "doc", "content": [{"type": "image", "attrs": {"asset_id": x}}]}
    image = post(asset_ids=[x], doc=embedded).json()
    assert image["doc"] == embedded
    assets = "/api/v1/assets/"
    assert a.delete(path, headers=keyed(a)).status_code == 204
    for target in (path, versions, src, sources + second["source_id"]):
        assert a.get(target).status_code == 404
    assert a.get(assets + y).status_code == 404
    assert a.get(assets + y + "/content").status_code == 404
    assert a.get(assets + x).status_code == 200
    assert a.delete(assets + x, headers=keyed(a)).status_code == 409
    assert a.delete(book, headers=keyed(a)).status_code == 204
    assert a.get(assets + x).status_code == 404
    assert a.get(sources + origin["basis_ids"][0]).status_code == 404
    assert db.execute(
        "SELECT count(*) FROM assets WHERE state='deleted' AND deleted_at IS NOT NULL"
    ).fetchone() == (2,)
    assert a.get(sources + image["source_id"]).status_code == 404
    assert not db.execute(
        "SELECT id FROM sources WHERE note_version_id IS NOT NULL AND invalidated_at IS NULL"
    ).fetchall()


def test_structured_text():
    paragraph = {
        "type": "paragraph",
        "content": [
            {"type": "text", "text": "甲", "marks": [{"type": "italic"}]},
            {"type": "hardBreak"},
            {"type": "text", "text": "乙"},
        ],
    }
    item = {"type": "listItem", "content": [paragraph]}
    tree = {
        "type": "doc",
        "content": [
            {"type": "blockquote", "content": [paragraph]},
            {"type": "orderedList", "attrs": {"start": 1, "type": None}, "content": [item]},
            {"type": "bulletList", "content": [item]},
        ],
    }
    assert document_text(tree, set()) == "甲\n乙\n甲\n乙\n甲\n乙"


def test_embedded_order():
    doc = {
        "type": "doc",
        "content": [{"type": "image", "attrs": {"asset_id": a}} for a in ("A", "B")],
    }
    with pytest.raises(ValueError):
        document_text(doc, ["B", "A"])
    assert document_text(doc, ["A", "B"]) == ""
