from uuid import UUID, uuid4
from datetime import datetime, timedelta, timezone
import psycopg
from afterread.adapters.postgres import reader_transaction
from afterread.api.session import SessionError
from afterread.companion.context import checked_inputs
from afterread.settings import database_url
from test_session import COOKIE

import pytest
import test_readings
from test_members import ACTIVATE, activation, invite, keyed
from test_session import browser, token, login
from afterread.adapters import litellm

library = test_readings.library
BASE = "/api/v1/"


@pytest.mark.parametrize("library", [None, "0401"], indirect=True)
def test_preparation(library, monkeypatch):
    a, db = library
    monkeypatch.setattr(
        litellm, "_catalog", lambda: pytest.fail("unexpected gateway request")
    )
    binding = str(uuid4())
    db.execute(
        "INSERT INTO model_bindings(id,purpose,alias,recipient,revision,enabled) VALUES (%s,'chat','paper','North',1,true)",
        (binding,),
    )
    db.execute(
        "INSERT INTO model_defaults(purpose,binding_id) VALUES ('chat',%s)", (binding,)
    )

    def post(path, status=201, headers=None, **body):
        r = a.post(BASE + path, json=body, headers=headers or keyed(a))
        assert r.status_code == status, r.text
        return r.json()

    def get(path):
        r = a.get(BASE + path)
        assert r.is_success, r.text
        return r.json()

    book = post("books", title="荔枝")["book_id"]
    start = f"books/{book}/readings"
    reading = post(start)["reading_id"]
    doc = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "先列期限"}]}
        ],
    }
    note = post(f"readings/{reading}/notes", kind="initial", doc=doc, think_later=False)
    source = note["source_id"]
    thread = post("threads", scope="run", reading_id=reading)["thread_id"]
    assert get("threads?reading_id=" + reading)["items"][0]["thread_id"] == thread
    path = f"threads/{thread}/runs"
    body = dict(
        scenario="discuss",
        question="如何验证？",
        consent="once",
        binding_id=binding,
        selected_source_ids=[source],
    )
    post(path, 422, **body, exclude_source_ids=[source])
    post(path, 409, **(body | dict(binding_id=str(uuid4()))))
    post(
        path, 409, **(body | dict(scenario="review_feedback", attempt_id=str(uuid4())))
    )
    post("grants", 404, binding_id=binding, source_ids=[source, str(uuid4())])
    assert not get("grants")["items"]
    headers = keyed(a)
    run = post(path, headers=headers, **body)
    assert run == post(path, headers=headers, **body)
    assert run["state"] == "pending"
    detail = "ai-runs/" + run["ai_run_id"]

    def inputs(client=a, send=False):
        with psycopg.connect(database_url(), autocommit=True) as conn:
            with reader_transaction(conn, client.cookies[COOKIE]) as reader:
                return checked_inputs(
                    (conn, reader), UUID(run["ai_run_id"]), before_send=send
                )

    assert set(inputs().values()) == {"如何验证？", "先列期限"}
    with monkeypatch.context() as patch:
        patch.setattr(
            litellm,
            "_catalog",
            lambda: [
                dict(alias="paper", purpose="chat", recipient="Changed", revision=1)
            ],
        )
        with pytest.raises(SessionError) as changed:
            inputs(send=True)
        assert changed.value.status == 409
    assert get(detail) == run
    messages = get(f"threads/{thread}/messages")["items"]
    assert len(messages) == 1 and messages[0]["body"] == body["question"]
    assert get("sources/" + messages[0]["source_id"])["text"] == body["question"]
    grants = get("grants")["items"]
    assert len(grants) == 2 and all(
        g["only_run_id"] == run["ai_run_id"] for g in grants
    )
    once = get("grants?source_id=" + source)["items"][0]
    revoke = BASE + "grants/" + once["grant_id"]
    with browser() as b:
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        with pytest.raises(SessionError) as denied:
            inputs(b)
        assert denied.value.status == 404
        assert b.get(BASE + detail).status_code == 404
        assert not b.get(BASE + "threads").json()["items"]
        assert not b.get(BASE + "grants").json()["items"]
        assert b.delete(revoke, headers=keyed(b)).status_code == 404
        assert (
            b.post(
                BASE + "grants",
                json=dict(binding_id=binding, source_ids=[source]),
                headers=keyed(b),
            ).status_code
            == 404
        )
    # Seed a future assistant reply and a follow-up which explicitly uses it.
    derived = str(uuid4())
    db.execute(
        """WITH reply AS (
        INSERT INTO messages(reader_id,thread_id,seq,speaker,body,state,ai_run_id)
        SELECT reader_id,thread_id,2,'assistant','派生内容','complete',id FROM ai_runs WHERE id=%s
        RETURNING reader_id,id)
        INSERT INTO sources(reader_id,id,message_id) SELECT reader_id,%s,id FROM reply""",
        (run["ai_run_id"], derived),
    )
    follow = post(path, **(body | dict(selected_source_ids=[derived])))
    key = keyed(a)
    for _ in range(2):
        assert a.delete(revoke, headers=key).status_code == 204
    assert get(detail)["state"] == "cancelled"
    assert get("ai-runs/" + follow["ai_run_id"])["state"] == "cancelled"
    assert a.get(BASE + "sources/" + derived).status_code == 404
    assert all(
        m["speaker"] == "reader" for m in get(f"threads/{thread}/messages")["items"]
    )
    with pytest.raises(SessionError) as cancelled:
        inputs()
    assert cancelled.value.status == 403
    assert post(path, headers=headers, **body)["state"] == "cancelled"
    assert get("sources/" + source)["text"] == "先列期限"
    args = dict(
        binding_id=binding,
        source_ids=[source, messages[0]["source_id"]],
        headers=keyed(a),
    )
    batch = post("grants", **args)
    assert batch == post("grants", **args) and len(batch["grants"]) == 2
    assert all("only_run_id" not in g for g in batch["grants"])
    content = dict(
        kind="knowledge", title="旧观点", doc=doc, mode="create", source_ids=[source]
    )
    draft = post("drafts", content=content, reading_id=reading)
    receipt = post(
        "drafts/" + draft["draft_id"] + "/confirm",
        200,
        content=content,
        expected_revision=draft["revision"],
    )
    card = get("cards/" + receipt["entity_id"])["current"]["source_id"]
    post(
        path,
        422,
        **(body | dict(selected_source_ids=[card], exclude_source_ids=[source])),
    )
    now = datetime.now(timezone.utc)
    sessions = f"readings/{reading}/sessions"
    later = post(
        sessions, occurred_at=(now - timedelta(hours=2)).isoformat(), progress_pct=60
    )
    future = post(
        f"readings/{reading}/notes",
        kind="thought",
        doc=doc,
        think_later=False,
        session_id=later["session_id"],
    )
    post(sessions, occurred_at=(now - timedelta(hours=1)).isoformat(), progress_pct=25)
    post(path, 409, **(body | dict(selected_source_ids=[future["source_id"]])))
    second = post(start, pause_reading_id=reading)["reading_id"]
    other = post("threads", scope="run", reading_id=second)["thread_id"]
    new_path = f"threads/{other}/runs"
    post(new_path, 409, **body)
    compare = body | dict(
        scenario="compare", initial_note_version_id=note["version_id"]
    )
    post(new_path, 409, **compare)
    current = post(
        f"readings/{second}/notes", kind="initial", doc=doc, think_later=False
    )
    compare["initial_note_version_id"] = current["version_id"]
    post(new_path, **compare)
    attempt = post("cards/" + receipt["entity_id"] + "/attempts", mode="self")[
        "attempt_id"
    ]
    feedback = dict(
        scenario="review_feedback",
        question="点评？",
        binding_id=binding,
        consent="once",
        attempt_id=attempt,
    )
    post(path, 409, **feedback)
    post(path, 409, **body)
    assert a.put(
        BASE + f"attempts/{attempt}/answer",
        headers=keyed(a),
        json={"answer": "先核对期限"},
    ).is_success
    post(path, **feedback)
    answer = get("cards/" + receipt["entity_id"] + "/answers")["items"][0]
    post(new_path, 409, **(body | dict(selected_source_ids=[answer["source_id"]])))
    home = post("threads", scope="library")["thread_id"]
    post(f"threads/{home}/runs", 409, **body)
    assert a.put(
        BASE + f"sources/{source}/visibility",
        headers=keyed(a),
        json=dict(
            searchable=True,
            cross_book=True,
            expected_revision=get("sources/" + source)["revision"],
        ),
    ).is_success
    post(f"threads/{home}/runs", **body)
    db.execute("UPDATE model_bindings SET enabled=false WHERE id=%s", (binding,))
    post(new_path, 409, **compare)
