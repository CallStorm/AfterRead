import json

import pytest

from test_members import keyed, invite, activation, ACTIVATE
from test_session import browser, login
from test_session import token
import test_readings

library = test_readings.library


@pytest.mark.parametrize("library", [None, "0403"], indirect=True)
def test_diagnostics(library, monkeypatch, caplog):
    from afterread.companion import agent
    from afterread.adapters import litellm

    from afterread.telemetry import details
    from unittest.mock import Mock

    tracer = Mock()
    monkeypatch.setattr(details.trace, "get_tracer", lambda *args, **kwargs: tracer)
    a, db = library
    model = dict(alias="paper", purpose="chat", recipient="North", revision=1)
    monkeypatch.setattr(litellm, "_catalog", lambda: [model])
    binding = str(
        db.execute("""
        INSERT INTO model_bindings(purpose,alias,recipient,revision,enabled)
        VALUES ('chat','paper','North',1,true) RETURNING id
    """).fetchone()[0]
    )
    db.execute(
        "INSERT INTO model_defaults(purpose,binding_id) VALUES ('chat',%s)", (binding,)
    )
    base = "/api/v1/"
    thread = a.post(
        base + "threads", headers=keyed(a), json={"scope": "library"}
    ).json()["thread_id"]
    calls = []
    monkeypatch.setenv("AFTERREAD_GATEWAY_KEY", "SECRET_MARKER")

    async def generate(work):
        calls.append(1)
        work.cite(str(work.question_id), "QUESTION_MARKER")
        await work.search("IMAGE_DESCRIPTION_MARKER")
        work.tokens = 23, 9
        yield "QUESTION_MARKER"

    monkeypatch.setattr(agent, "generate", generate)

    def ask():
        body = dict(
            scenario="discuss",
            question="QUESTION_MARKER",
            consent="once",
            binding_id=binding,
        )
        run = a.post(
            base + "threads/" + thread + "/runs", headers=keyed(a), json=body
        ).json()
        path = base + "ai-runs/" + run["ai_run_id"]
        assert "RUN_FINISHED" in a.post(path + "/stream", headers=token(a)).text
        assert (
            a.get(
                base + "messages/" + run["question_message_id"] + "/details"
            ).status_code
            == 404
        )
        return base + "messages/" + a.get(path).json()["answer"]["message_id"]

    msg = ask()
    with browser() as other:
        assert (
            other.post(
                ACTIVATE, json=activation(invite(a)), headers=token(other)
            ).status_code
            == 200
        )
        login(other, "bob")
        assert other.get(msg + "/details").status_code == 404
        assert (
            other.put(
                msg + "/feedback", headers=keyed(other), json={"category": "helpful"}
            ).status_code
            == 404
        )

    def read():
        resp = a.get(msg + "/details")
        assert resp.status_code == 200, resp.text
        return resp.json()

    data = read()
    assert (
        data["diagnostics"] == "available" and data["citations"][0]["kind"] == "quote"
    )
    assert data["used_source_ids"] == [data["citations"][0]["source_id"]]
    assert [x["stage"] for x in data["steps"]] == ["prepare", "lookup", "answer"]
    assert (
        data["steps"][-1]["in_tokens"] == 23
        and data["steps"][-1]["binding_id"] == binding
    )
    assert "_MARKER" not in caplog.text + json.dumps(data) + str(
        db.execute("SELECT * FROM diagnostics").fetchall()
    )
    assert tracer.start_span.call_count >= 3
    assert "_MARKER" not in str(tracer.start_span.call_args_list)
    h = keyed(a)

    def rate(key, category):
        return a.put(
            msg + "/feedback", headers=key, json={"category": category}
        ).status_code

    assert rate(h, "helpful") == rate(h, "helpful") == 204
    assert rate(h, "spoiler") == 409
    assert rate(keyed(a), "source_error") == 204
    db.execute("UPDATE diagnostics SET recorded_at=now()-interval '168 hours'")
    db.execute(
        "UPDATE ai_runs SET finished_at=now()-interval '168 hours',started_at=now()-interval '169 hours'"
    )
    old = read()
    assert old["diagnostics"] == "expired" and "steps" not in old
    assert old["citations"] == data["citations"]
    assert db.execute("SELECT count(*) FROM diagnostics").fetchone()[0] == 3
    db.execute("SELECT purge_diagnostics()")
    assert db.execute("SELECT count(*) FROM diagnostics").fetchone()[0] == 0
    assert db.execute("SELECT category FROM answer_feedback").fetchall() == [
        ("source_error",)
    ]
    assert read() == old
    db.execute("UPDATE content_grants SET revoked_at=now()")
    assert read()["used_source_ids"] == read()["citations"] == []
    history = a.get(base + "threads/" + thread + "/messages").json()["items"]
    assert all(not item.get("citations") for item in history)
    db.execute("REVOKE INSERT ON diagnostics FROM afterread_app")
    msg = ask()
    assert read()["diagnostics"] == "missing" and len(calls) == 2
    db.execute("REVOKE SELECT ON diagnostics FROM afterread_app")
    assert read()["diagnostics"] == "missing" and len(calls) == 2
