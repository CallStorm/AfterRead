import pytest
from test_members import keyed
from test_session import token
import test_readings

library = test_readings.library


@pytest.mark.parametrize("library", [None, "0502"], indirect=True)
def test_memory(library, monkeypatch):
    from afterread.adapters import litellm
    from afterread.companion import agent

    a, db = library
    monkeypatch.setattr(
        litellm,
        "_catalog",
        lambda: [dict(alias="paper", purpose="chat", recipient="North", revision=1)],
    )
    binding = str(
        db.execute("""INSERT INTO model_bindings(purpose,alias,recipient,revision,enabled)
        VALUES ('chat','paper','North',1,true) RETURNING id""").fetchone()[0]
    )
    db.execute(
        "INSERT INTO model_defaults(purpose,binding_id) VALUES ('chat',%s)", (binding,)
    )
    base = "/api/v1/"

    def call(path, body=None, method="post", status=None):
        r = a.request(method, base + path, headers=keyed(a), json=body)
        assert r.status_code == status if status else r.is_success, (path, r.text)
        if r.is_success and r.content:
            return r.json()

    def items(path):
        return a.get(base + path).json()["items"]

    thread = call("threads", dict(scope="library"))["thread_id"]
    seen = []

    async def generate(work):
        hits = await work.search("荔枝")
        seen.append((work.history, list(work.texts.values()), hits, work.provenance))
        yield "答复" + work.texts[work.question_id]

    monkeypatch.setattr(agent, "generate", generate)

    def ask(text, **opts):
        run = call(
            "threads/" + thread + "/runs",
            dict(
                scenario="discuss",
                question=text,
                binding_id=binding,
                consent="once",
                **opts,
            ),
        )
        response = a.post(
            base + "ai-runs/" + run["ai_run_id"] + "/stream", headers=token(a)
        )
        assert "RUN_FINISHED" in response.text, response.text
        return [
            m["source_id"]
            for m in items("threads/" + thread + "/messages")
            if m["ai_run_id"] == run["ai_run_id"]
        ]

    q = ask("荔枝旧标记")
    assert len(q) == 2
    grants = call("grants", dict(source_ids=q, binding_id=binding))["grants"]
    ask("继续")
    assert "荔枝旧标记" in seen[-1][1]
    ask("排除", exclude_source_ids=q[:1])
    assert "旧标记" not in str(seen[-1])
    ask("归纳")
    assert "荔枝旧标记" in seen[-1][0][0]["summary"] and len(seen[-1][1]) == 1
    assert (
        db.execute(
            "SELECT count(*) FROM source_links WHERE relation='summary'"
        ).fetchone()[0]
        == 2
    )
    ask("请核对原话")
    assert "荔枝旧标记" in seen[-1][1] and "summary" not in seen[-1][0][0]
    ask("再问")
    assert db.execute("SELECT count(*) FROM summaries").fetchone()[0] == 1
    # While reviewing, neither a restored conversation nor a fresh request may leak hints.
    doc = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "运输方案"}]}
        ],
    }
    content = dict(
        kind="knowledge", title="岭南标题标记", doc=doc, mode="create", source_ids=[]
    )
    draft = call("drafts", dict(content=content))
    receipt = call(
        "drafts/" + draft["draft_id"] + "/confirm",
        dict(content=content, expected_revision=draft["revision"]),
    )
    attempt = call("cards/" + receipt["entity_id"] + "/attempts", dict(mode="self"))[
        "attempt_id"
    ]
    for endpoint in ("threads/" + thread + "/messages", "sources/" + q[0]):
        hidden = a.get(base + endpoint)
        assert hidden.status_code == 409 and "旧标记" not in hidden.text
    call(
        "threads/" + thread + "/runs",
        dict(scenario="discuss", question="提示", binding_id=binding, consent="once"),
        status=409,
    )
    call("attempts/" + attempt + "/answer", dict(answer="先试运"), method="put")
    call("grants/" + grants[0]["grant_id"], method="delete")
    assert db.execute("SELECT body FROM summaries").fetchone()[0] is None
    ask("撤回后")
    assert "旧标记" not in str(seen[-1])

    book = call("books", dict(title="长安的荔枝"))["book_id"]
    reading = call("books/" + book + "/readings", {})["reading_id"]
    doc["content"][0]["content"][0]["text"] = "荔枝跨书运输"
    note = call(
        "readings/" + reading + "/notes",
        dict(doc=doc, kind="thought", think_later=False),
    )
    source = note["source_id"]
    path = "sources/" + source
    call(
        path + "/visibility",
        dict(
            expected_revision=a.get(base + path).json()["revision"],
            searchable=True,
            cross_book=True,
        ),
        method="put",
    )
    grant = call("grants", dict(source_ids=[source], binding_id=binding))["grants"][0]
    ask("找原话")
    assert seen[-1][2] == {source: "荔枝跨书运输"}
    metadata = seen[-1][3][source]
    assert (
        metadata["book"] == "长安的荔枝"
        and metadata["speaker"] == "reader"
        and metadata["date"]
    )
    # An independent second reading cannot inherit the first thread or its book clues.
    home = thread
    thread = call("threads", dict(scope="run", reading_id=reading))["thread_id"]
    old = ask("荔枝第一遍消息")
    call("grants", dict(source_ids=old, binding_id=binding))
    ask("继续一")
    ask("继续二")
    ask("继续三")
    assert "第一遍消息" in str(seen[-1][0])
    db.execute("UPDATE summaries SET body='特有摘要标记' WHERE thread_id=%s", (thread,))
    second = call("books/" + book + "/readings", dict(pause_reading_id=reading))[
        "reading_id"
    ]
    thread = call("threads", dict(scope="run", reading_id=second))["thread_id"]
    assert not items("threads/" + thread + "/messages")
    ask("独立回想")
    for marker in ("第一遍消息", "特有摘要标记", "长安的荔枝", "荔枝跨书运输"):
        assert marker not in str(seen[-1])
    thread = home
    call("grants/" + grant["grant_id"], method="delete")
    binding = str(
        db.execute("""INSERT INTO model_bindings(purpose,alias,recipient,revision,enabled)
      VALUES('chat','new','South',1,true) RETURNING id""").fetchone()[0]
    )
    db.execute(
        "UPDATE model_defaults SET binding_id=%s WHERE purpose='chat'", (binding,)
    )
    monkeypatch.setattr(
        litellm,
        "_catalog",
        lambda: [dict(alias="new", purpose="chat", recipient="South", revision=1)],
    )
    ask("换接收方")
    assert not seen[-1][0] and not seen[-1][2] and "旧标记" not in str(seen[-1])

    goal = dict(
        kind="profile", category="goal", statement="理解项目风险", source_ids=[]
    )
    draft = call("drafts", dict(content=goal))
    receipt = call(
        "drafts/" + draft["draft_id"] + "/confirm",
        dict(content=goal, expected_revision=draft["revision"]),
    )
    gid = receipt["source_id"]
    call("grants", dict(source_ids=[gid], binding_id=binding))
    ask("阅读重点")
    assert "理解项目风险" in str(seen[-1][1])
    ask("排除目标", exclude_source_ids=[gid])
    assert "理解项目风险" not in str(seen[-1])
