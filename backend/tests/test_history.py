import psycopg
import pytest
import test_readings
from test_members import ACTIVATE, activation, invite, keyed, together
from test_session import COOKIE, browser, login, token

from afterread.adapters.postgres import reader_transaction
from afterread.modules.practice.history import tried_count
from afterread.settings import database_url

library = test_readings.library
P = "/api/v1/practices"
D = "/api/v1/drafts"
DATE = "2020-02-01T00:00:00Z"


def test_tried_count():
    events = [("p1", "plan"), ("p1", "postpone"), ("p2", "not_yet")]
    assert tried_count(events) == 0
    assert tried_count(events + [("p1", "attempt"), ("p1", "result")]) == 1


@pytest.mark.parametrize("library", [None, "0302"], indirect=True)
def test_practice_history(library):
    a, db = library

    def post(path, **data):
        res = a.post(path, headers=keyed(a), json=data)
        assert res.is_success, res.text
        return res.json()

    def accept(content, **fields):
        d = post(D, content=content, **fields)
        path = D + "/" + d["draft_id"]
        receipt = post(
            path + "/confirm", content=content, expected_revision=d["revision"]
        )
        assert a.get(path).json()["receipt"] == receipt
        return receipt

    cards, books = [], []
    for name in ["one", "two"]:
        book = post("/api/v1/books", title=name)["book_id"]
        books.append(book)
        run = post("/api/v1/books/" + book + "/readings")["reading_id"]
        for _ in range(2):
            post("/api/v1/readings/" + run + "/sessions", occurred_at=DATE, minutes=5)
        doc = {
            "type": "doc",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": name}]}
            ],
        }
        new = {
            "kind": "knowledge",
            "mode": "create",
            "doc": doc,
            "title": name,
            "source_ids": [],
        }
        card = accept(new, reading_id=run)
        cards.append(card)
        accept(
            dict(
                new,
                mode="revise",
                target_card_id=card["entity_id"],
                base_version_id=card["version_id"],
            ),
            reading_id=run,
        )

    basis = [c["source_id"] for c in cards]
    plan = {
        "kind": "practice",
        "plan": "try",
        "expected_result": "yes",
        "next_followup_at": DATE,
        "source_ids": basis,
    }
    assert (
        a.post(
            D, json={"content": dict(plan, source_ids=[])}, headers=keyed(a)
        ).status_code
        == 422
    )
    receipt = accept(plan)
    path = P + "/" + receipt["entity_id"]
    source = "/api/v1/sources/" + receipt["source_id"]
    assert a.get(source).json()["kind"] == "practice_event"
    assert a.get(path).json()["plan"]["expected_result"] == "yes"
    assert (
        a.get("/api/v1/today").json()["followups"][0]["practice_id"]
        == receipt["entity_id"]
    )
    for book in books:
        assert (
            a.get(P, params={"book_id": book}).json()["items"][0]["plan"]["source_ids"]
            == basis
        )
    events = path + "/events"

    def record(seq, kind, **kwargs):
        body = dict(expected_seq=seq, kind=kind, occurred_at=DATE, **kwargs)
        headers = keyed(a)
        res = a.post(events, json=body, headers=headers)
        assert res.status_code == 201, res.text
        assert a.post(events, json=body, headers=headers).json() == res.json()

    record(1, "postpone", next_followup_at=DATE)
    record(2, "not_yet")
    assert a.get(P).json()["tried_count"] == 0
    record(3, "amend", text="adjust")
    record(4, "attempt", text="done")
    record(5, "result", text="done", next_followup_at=DATE)
    assert (
        a.post(
            events,
            json={"expected_seq": 5, "kind": "stop", "occurred_at": DATE},
            headers=keyed(a),
        ).status_code
        == 409
    )
    record(6, "stop")
    assert not a.get("/api/v1/today").json()["followups"]
    assert (
        a.get(P, params={"card_id": cards[0]["entity_id"]}).json()["tried_count"] == 1
    )
    assert a.get("/api/v1/books/" + book + "/progress").json() == {
        "reading_count": 1,
        "reading_days": 1,
        "card_count": 1,
        "revision_count": 1,
        "practice_count": 1,
        "tried_practice_count": 1,
    }
    assert [e["seq"] for e in a.get(events).json()["items"]] == list(range(7, 0, -1))
    second = accept(plan)
    with browser() as b:
        login(b)
        target = P + "/" + second["entity_id"] + "/events"
        action = {
            "expected_seq": 1,
            "kind": "amend",
            "source_ids": basis,
            "occurred_at": DATE,
        }
        ok, stale = together(
            lambda: a.post(target, json=action, headers=keyed(a)),
            lambda: b.post(target, json=action, headers=keyed(b)),
        )
        assert (ok.status_code, stale.status_code) == (201, 409)
        assert ok.json()["next_followup_at"] == DATE
        first = a.get(target + "?limit=1").json()
        assert (
            a.get(target, params={"cursor": first["next_cursor"]}).json()["items"][0][
                "seq"
            ]
            == 1
        )
    page = a.get(P + "?limit=1").json()
    assert page["total_count"] == 2 and page["tried_count"] == 1
    assert a.get(P, params={"cursor": page["next_cursor"]}).json()["tried_count"] == 1
    with browser() as b:
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        assert b.get(P).json()["total_count"] == 0
        assert b.get(events).status_code == b.get(source).status_code == 404
        with (
            psycopg.connect(database_url()) as conn,
            reader_transaction(conn, b.cookies[COOKIE]),
        ):
            for table in ("practices", "practice_events"):
                assert not conn.execute(f"SELECT id FROM {table}").fetchall()
    assert a.delete(path, headers=keyed(a)).status_code == 204
    assert a.get(path).status_code == a.get(source).status_code == 404
    assert db.execute(
        "SELECT count(*) FROM practice_events WHERE practice_id=%s AND (text IS NOT NULL OR expected_result IS NOT NULL)",
        (receipt["entity_id"],),
    ).fetchone() == (0,)
