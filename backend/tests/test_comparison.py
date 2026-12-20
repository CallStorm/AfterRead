import httpx2
import pytest
import test_readings
from test_members import ACTIVATE, activation, invite, keyed
from test_readings import BOOKS, RUNS
from test_session import browser, login, token

library = test_readings.library


def test_can_compare():
    from afterread.modules.reading.comparison import can_compare

    assert can_compare("r2", "r2", "initial", True)
    assert not can_compare("r2", "r1", "initial", True)
    assert not can_compare("r2", "r2", "excerpt", True)
    assert not can_compare("r2", "r2", "initial", False)


@pytest.mark.parametrize("library", [None], indirect=True)
def test_private_comparison(library, monkeypatch):
    a, _ = library
    outbound = []

    def reject(transport, request):
        outbound.append(request.method)
        raise AssertionError("unexpected model or network request")

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", reject)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", reject)

    def post(path, client=a, **fields):
        res = client.post(path, json=fields, headers=keyed(client))
        assert res.is_success, res.text
        return res.json()

    def runs():
        return BOOKS + "/" + post(BOOKS, title="同名书")["book_id"] + "/readings"

    def doc(text):
        return {
            "type": "doc",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": text}]}
            ],
        }

    def note(run, text, kind="initial"):
        return post(RUNS + run + "/notes", kind=kind, think_later=False, doc=doc(text))

    def save(run, client=a, **changes):
        content = (
            dict(
                kind="knowledge",
                title="旧结论",
                doc=doc("依据"),
                mode="create",
                source_ids=[],
            )
            | changes
        )
        draft = post("/api/v1/drafts", client=client, content=content, reading_id=run)
        return post(
            "/api/v1/drafts/" + draft["draft_id"] + "/confirm",
            client=client,
            content=content,
            expected_revision=draft["revision"],
        )

    book = runs()
    old = post(book)["reading_id"]
    prior = note(old, "旧判断")
    revised = post(
        "/api/v1/notes/" + prior["note_id"] + "/versions",
        base_version_id=prior["version_id"],
        doc=doc("修正"),
    )
    first = save(old, source_ids=[prior["source_id"]])
    card = first["entity_id"]
    other = post(runs())["reading_id"]
    unrelated = save(other)
    note(other, "别书")
    current = post(book, pause_reading_id=old)["reading_id"]
    initial = note(current, "本遍")
    latest = save(
        current, mode="revise", target_card_id=card, base_version_id=first["version_id"]
    )
    path = RUNS + current + "/comparisons"

    def compare(basis=initial, client=a, **target):
        return client.post(
            path,
            json=dict(initial_note_version_id=basis["version_id"], **target),
            headers=token(client),
        )

    for invalid in (prior, note(current, "摘录", "excerpt"), latest):
        denied = compare(invalid)
        assert denied.status_code == 409 and denied.json()["code"] == "ANSWER_REQUIRED"
        assert "旧结论" not in denied.text

    with browser() as b:
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        assert compare(client=b).status_code == 404
        foreign_book = post(BOOKS, client=b, title="同名书")["book_id"]
        foreign_run = post(BOOKS + "/" + foreign_book + "/readings", client=b)[
            "reading_id"
        ]
        foreign_note = post(
            RUNS + foreign_run + "/notes",
            client=b,
            kind="initial",
            think_later=False,
            doc=doc("他人的判断"),
        )
        foreign_card = save(foreign_run, client=b)
        assert compare(foreign_note).status_code == 409
        assert compare(card_id=foreign_card["entity_id"]).status_code == 404

    assert compare(card_id=unrelated["entity_id"]).status_code == 404
    result = compare().json()
    assert result["current_source_id"] == initial["source_id"]
    assert result["previous_source_ids"] == [revised["source_id"], prior["source_id"]]
    assert [v["version_id"] for v in result["candidates"]] == [latest["version_id"]]
    assert compare(card_id=card).json() == result

    for record, field, parent in (
        (prior, "note_id", prior["note_id"]),
        (first, "card_id", card),
    ):
        source = a.get("/api/v1/sources/" + record["source_id"]).json()
        assert source[field] == parent and source["version_no"] == 1
        assert source["created_at"] and source["entity_id"] == record["version_id"]

    post("/api/v1/cards/" + card + "/attempts", mode="self")
    assert compare().json()["candidates"] == []
    assert compare().json()["previous_source_ids"] == []
    for record in (prior, revised):
        assert a.get("/api/v1/sources/" + record["source_id"]).status_code == 409
    assert a.get("/api/v1/sources/" + initial["source_id"]).status_code == 200
    assert compare(card_id=card).status_code == 409
    assert (
        a.delete("/api/v1/notes/" + initial["note_id"], headers=keyed(a)).status_code
        == 204
    )
    assert compare().status_code == 409
    assert not outbound
