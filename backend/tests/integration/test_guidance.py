import pytest
from test_members import keyed, invite, activation, ACTIVATE
from test_session import token, browser, login
import test_readings

library = test_readings.library


@pytest.mark.parametrize("library", [None, "0404"], indirect=True)
def test_guidance(library, monkeypatch):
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

    def create(text, old=None, reject=False):
        c = dict(kind="profile", category="goal", statement=text, source_ids=[])
        if old:
            c["base_profile_version_id"] = old
        draft = call("drafts", dict(content=c))
        path = "drafts/" + draft["draft_id"]
        if reject:
            call(
                path + "/state",
                dict(expected_revision=draft["revision"], state="rejected"),
            )
            return
        return call(
            path + "/confirm", dict(content=c, expected_revision=draft["revision"])
        )

    create("被拒绝", reject=True)
    assert items("profile") == []
    first = create("组织管理")
    second = create("历史背景")
    assert len(items("profile")) == 2
    profile = "profile/" + first["entity_id"]
    assert items(profile + "/versions")[0]["content"]["statement"] == "组织管理"
    assert len(items("prompts")) == 6
    template = call(
        "prompts", dict(scenario="guide", expected_revision="0", template="先提问")
    )
    call("prompts/reset", dict(scenario="guide", expected_revision="0"), status=409)
    thread = call("threads", dict(scope="library"))["thread_id"]

    def prepare(goal, scenario="guide", status=201):
        body = dict(
            question="长安的荔枝",
            binding_id=binding,
            scenario=scenario,
            consent="once",
            selected_source_ids=[goal["source_id"]],
        )
        if scenario == "guide":
            body["prompt_version_id"] = template["prompt_version_id"]
        return call("threads/" + thread + "/runs", body, status=status)

    async def generate(work):
        text = "".join(work.texts.values())
        assert "被拒绝" not in text
        assert ("组织管理" in text) != ("历史背景" in text)
        if work.scenario == "recommend":
            assert work.recommend("候选书", text)
            assert work.recommend("另一本", text)
        yield work.template + text

    monkeypatch.setattr(agent, "generate", generate)

    def stream(run):
        path = base + "ai-runs/" + run["ai_run_id"]
        r = a.post(path + "/stream", headers=token(a))
        assert "RUN_FINISHED" in r.text, r.text
        return a.get(path).json()

    prepared = prepare(first)
    assert (
        call("prompts/reset", dict(scenario="guide", expected_revision="1"))["origin"]
        == "system"
    )
    assert stream(prepared)["answer"]["body"].startswith("先提问")
    for goal, text in [(first, "组织管理"), (second, "历史背景")]:
        assert text in stream(prepare(goal))["answer"]["body"]
        assert len(stream(prepare(goal, "recommend"))["recommendation_ids"]) == 2
        recs = items("recommendations")
        assert recs[0]["rank"] == 1 and text in recs[0]["reason"]
    with browser() as other:
        assert (
            other.post(
                ACTIVATE, json=activation(invite(a)), headers=token(other)
            ).status_code
            == 200
        )
        login(other, "bob")
        assert other.get(base + "profile").json()["items"] == []
        assert other.get(base + profile + "/versions").status_code == 404
        assert other.delete(base + profile, headers=keyed(other)).status_code == 404
        assert other.get(base + "recommendations").json()["items"] == []
        assert (
            other.post(
                base + "recommendations/" + recs[0]["recommendation_id"] + "/ignore",
                headers=keyed(other),
            ).status_code
            == 404
        )
        assert (
            other.post(
                base + "books",
                headers=keyed(other),
                json=dict(
                    title=recs[0]["title"],
                    recommendation_id=recs[0]["recommendation_id"],
                ),
            ).status_code
            == 404
        )
        assert all(
            p["revision"] == "0" for p in other.get(base + "prompts").json()["items"]
        )
    assert not items("books")
    call("recommendations/" + recs[0]["recommendation_id"] + "/ignore")
    assert not items("books")
    book = call(
        "books",
        dict(title=recs[1]["title"], recommendation_id=recs[1]["recommendation_id"]),
    )
    assert book["wanted"] and items("books/" + book["book_id"] + "/readings") == []
    call(
        profile + "/status",
        dict(disabled=True, base_version_id=first["version_id"]),
        "put",
    )
    prepare(first, status=409)
    call(
        profile + "/status",
        dict(disabled=False, base_version_id=first["version_id"]),
        "put",
    )
    create("新版", first["version_id"])
    prepare(first, status=409)
    assert len(items(profile + "/versions")) == 2
    call(profile, method="delete", status=204)
    assert len(items("profile")) == 1 and len(items("recommendations")) == 2
    assert len(items("books")) == 1

    async def observe(work):
        assert work.observe("preference", "每次给一道思考题")
        yield "请核对观察。"

    monkeypatch.setattr(agent, "generate", observe)
    run = stream(prepare(second, "discuss"))
    draft_path = "drafts/" + run["draft_ids"][0]
    pending = a.get(base + draft_path).json()
    assert pending["state"] == "pending" and len(items("profile")) == 1
    assert pending["content"]["kind"] == "profile"
    call(
        draft_path + "/confirm",
        dict(expected_revision=pending["revision"], content=pending["content"]),
    )
    assert len(items("profile")) == 2
    grant = next(g for g in items("grants") if g.get("only_run_id") == run["ai_run_id"])
    call("grants/" + grant["grant_id"], method="delete")
    assert len(items("profile")) == 1
