import asyncio
import json
from threading import Event
import pytest
import test_readings
from test_members import keyed, together
from test_session import browser, login, token
from checks.stream import resume_action

library = test_readings.library


def test_resume_action():
    assert resume_action("running") == "poll"
    assert resume_action("done") == "restore"
    assert resume_action("unknown") == "verify"


@pytest.mark.parametrize("library", [None], indirect=True)
def test_stream(library, monkeypatch):
    from afterread.companion import agent
    from afterread.adapters import litellm

    a, db = library
    model = dict(alias="paper", purpose="chat", recipient="North", revision=1)
    monkeypatch.setattr(litellm, "_catalog", lambda: [model])
    binding = str(
        db.execute(
            "INSERT INTO model_bindings(purpose,alias,recipient,revision,enabled) VALUES ('chat','paper','North',1,true) RETURNING id"
        ).fetchone()[0]
    )
    db.execute(
        "INSERT INTO model_defaults(purpose,binding_id) VALUES ('chat',%s)", (binding,)
    )
    base = "/api/v1/"
    thread = a.post(
        base + "threads", headers=keyed(a), json={"scope": "library"}
    ).json()["thread_id"]

    def prepare():
        body = dict(
            scenario="organize",
            question="如何验证？",
            consent="once",
            binding_id=binding,
        )
        res = a.post(base + "threads/" + thread + "/runs", headers=keyed(a), json=body)
        assert res.status_code == 201, res.text
        return base + "ai-runs/" + res.json()["ai_run_id"]

    calls = []

    async def generate(work):
        calls.append(1)
        work.draft = ("试验", "先试一小步")
        work.cite(str(next(iter(work.texts))), "如何验证")
        work.cite(str(next(iter(work.texts))), "伪造原文")
        yield "如何验证"
        yield "？先试一小步。"

    monkeypatch.setattr(agent, "generate", generate)
    path = prepare()
    with browser() as b:
        login(b)
        h1, h2 = token(a), token(b)
        ok, conflict = together(
            lambda: a.post(path + "/stream", headers=h1),
            lambda: b.post(path + "/stream", headers=h2),
        )
        assert ok.status_code == 200 and conflict.status_code == 409
        assert conflict.json()["code"] == "RUN_ALREADY_STARTED"
        assert len(calls) == 1
        events = [
            json.loads(line[6:])
            for line in ok.text.splitlines()
            if line.startswith("data: ")
        ]
        assert (
            events[0]["type"] == "RUN_STARTED" and events[-1]["type"] == "RUN_FINISHED"
        )
        assert sum(e.get("name") == "afterread.citation" for e in events) == 1
        run = a.get(path).json()
        assert (
            run["state"] == "done" and run["answer"]["body"] == "如何验证？先试一小步。"
        )
        assert run["answer"]["citations"][0]["kind"] == "quote"
        assert run["answer"]["citations"][0]["location"] == "第 1–4 字"
        assert (
            a.get(base + "drafts/" + run["draft_ids"][0]).json()["state"] == "pending"
        )
        assert not a.get(base + "cards").json()["items"]

        # Even a permitted note is unavailable until a separate grant exists.
        def post(name, **body):
            response = a.post(base + name, headers=keyed(a), json=body)
            assert response.is_success, response.text
            return response.json()

        book = post("books", title="甲")["book_id"]
        reading = post("books/" + book + "/readings")["reading_id"]
        note = post(
            f"readings/{reading}/notes",
            kind="thought",
            think_later=False,
            doc={
                "type": "doc",
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": "水路试验"}],
                    }
                ],
            },
        )
        source = note["source_id"]
        url = base + "sources/" + source
        assert a.put(
            url + "/visibility",
            headers=keyed(a),
            json=dict(
                searchable=True,
                cross_book=True,
                expected_revision=a.get(url).json()["revision"],
            ),
        ).is_success
        lookups = []

        async def search(work):
            lookups.append(await work.search("水路"))
            lookups.append(await work.search("无结果"))
            with pytest.raises(RuntimeError):
                await work.search("第三轮")
            yield "正文"

        monkeypatch.setattr(agent, "generate", search)
        for granted in (False, True):
            if granted:
                post("grants", source_ids=[source], binding_id=binding)
            path = prepare()
            stream = a.post(path + "/stream", headers=token(a))
            assert stream.text.count("afterread.progress") == 2
            assert "水路" not in stream.text
            assert a.get(path).json()["state"] == "done"
        assert lookups == [{}, {}, {source: "水路试验"}, {}]

        path = prepare()

        async def broken(work):
            yield "已保留"
            raise TimeoutError("private failure")

        monkeypatch.setattr(agent, "generate", broken)
        stream = a.post(path + "/stream", headers=token(a))
        assert "private failure" not in stream.text
        run = a.get(path).json()
        assert run["state"] == "unknown" and run["answer"]["state"] == "interrupted"
        assert run["answer"]["body"] == "已保留"
        details = a.get(base + "messages/" + run["answer"]["message_id"] + "/details")
        assert details.json()["steps"][-1]["error_code"] == "RUN_INTERRUPTED"
        assert "private failure" not in details.text
        assert a.post(path + "/stream", headers=token(a)).status_code == 409

        path = prepare()
        ready = Event()
        resume = Event()

        async def slow(work):
            yield "已保存"
            ready.set()
            await asyncio.to_thread(resume.wait, 5)
            yield "迟到的回答"

        monkeypatch.setattr(agent, "generate", slow)

        def cancel():
            assert ready.wait(6)
            res = b.post(path + "/cancel", headers=keyed(b))
            resume.set()
            return res

        results = together(lambda: a.post(path + "/stream", headers=token(a)), cancel)
        assert all(r.is_success for r in results)
        run = a.get(path).json()
        assert run["state"] == "cancelled" and run["answer"]["body"] == "已保存"
        ready.clear()
        resume.clear()
        path = prepare()

        def withdraw():
            assert ready.wait(6)
            grants = b.get(base + "grants").json()["items"]
            grant = next(
                g for g in grants if g.get("only_run_id") == path.split("/")[-1]
            )
            res = b.delete(base + "grants/" + grant["grant_id"], headers=keyed(b))
            resume.set()
            return res

        results = together(lambda: a.post(path + "/stream", headers=token(a)), withdraw)
        assert all(r.is_success for r in results)
        run = a.get(path).json()
        assert run["state"] == "cancelled" and "answer" not in run
        path = prepare()
        db.execute(
            "UPDATE ai_runs SET state='running',lease_expires_at=now()-interval '1 minute' WHERE id=%s",
            (path.split("/")[-1],),
        )
        assert a.get(path).json()["state"] == "unknown"
        assert a.post(path + "/stream", headers=token(a)).status_code == 409
