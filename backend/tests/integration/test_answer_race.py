from datetime import datetime, timedelta

import pytest
import test_readings
from test_confirm_race import NEW, C, S, confirm, create
from test_members import ACTIVATE, activation, invite, keyed, together
from test_session import browser, login, token

library = test_readings.library
TODAY = "/api/v1/today"
DUE = {"state": "active", "next_due_at": "2020-01-01T00:00:00Z"}


def answer(client, path, text="我的判断", **extra):
    return client.put(path + "/answer", json={"answer": text, **extra}, headers=keyed(client))


@pytest.mark.parametrize("library", [None, "0301"], indirect=True)
def test_answer_race(library):
    a, db = library
    receipt = confirm(a, create(a, dict(NEW, review_question="观点就是理解吗？"))).json()
    card = C + "/" + receipt["entity_id"]
    history = card + "/answers"

    def schedule(**changes):
        return a.put(card + "/schedule", json=DUE | changes, headers=keyed(a))

    def start(mode="due"):
        key = keyed(a)

        def issue():
            return a.post(card + "/attempts", json={"mode": mode}, headers=key)

        res = issue()
        assert res.status_code == 201, res.text
        q = res.json()
        path = "/api/v1/attempts/" + q["attempt_id"]
        assert issue().json() == a.get(path).json() == q
        assert set(q) == {"attempt_id", "question", "started_at", "hint_used"}
        assert all(secret not in res.text for secret in ("观点", "理解", receipt["source_id"]))
        return path

    assert a.put(card + "/schedule", json={"state": "active"}, headers=keyed(a)).status_code == 422
    initial = schedule().json()
    assert a.get(card).json()["schedule"] == initial
    assert schedule().status_code == 409
    assert len(a.get(TODAY).json()["reviews"]) == 1
    x, y = start(), start()
    assert a.get(card).status_code == 409
    assert a.get(C).json()["items"] == []
    assert a.get(TODAY).json()["open_attempt_ids"] == [path.split("/")[-1] for path in (y, x)]
    assert a.get(x + "/comparison").json()["code"] == "ANSWER_REQUIRED"
    assert a.get(history).status_code == 409
    assert answer(a, x, "  ").status_code == 422
    assert answer(a, x, card_version_id=receipt["version_id"]).status_code == 422
    assert a.post(x + "/hint", headers=keyed(a)).is_success
    assert a.get(x).json()["hint_used"]
    with browser() as b:
        login(b)
        first, second = together(lambda: answer(a, x), lambda: answer(b, y))
        assert first.status_code == second.status_code == 200, first.text + second.text
    results = [first.json(), second.json()]
    assert {r["schedule_effect"] for r in results} == {"advanced", "already_advanced"}
    assert a.get(x).status_code == 409
    assert db.execute(
        "SELECT count(*) FROM review_attempts WHERE answered_at IS NOT NULL"
    ).fetchone() == (2,)
    assert answer(a, x).json() == results[0]
    assert answer(a, x, "替换").status_code == 409

    def check_interval(days, count):
        plan = a.get(card).json()["schedule"]
        assert plan["completed_count"] == count
        assert datetime.fromisoformat(plan["next_due_at"]) - datetime.fromisoformat(
            plan["last_answered_at"]
        ) == timedelta(days=days)
        assert a.get(TODAY).json()["reviews"] == []
        return plan["revision"]

    assert a.get(TODAY).json()["open_attempt_ids"] == []
    assert len(a.get(C).json()["items"]) == 1
    revision = check_interval(7, 1)
    assert len(a.get(history).json()["items"]) == 2
    # One submitted answer must not reveal the card to a second open attempt.
    first_open, second_open = start("self"), start("self")
    assert answer(a, first_open).is_success
    assert a.get(card).status_code == 409
    assert a.get(first_open + "/comparison").status_code == 409
    assert a.get(history).status_code == 409
    assert a.post(second_open + "/hint?leave=true", headers=keyed(a)).is_success
    assert a.get(first_open + "/comparison").is_success
    assert len(a.get(history).json()["items"]) == 3
    source = S + results[0]["source_id"]
    assert a.get(source).json()["text"] == "我的判断"
    z = start("self")
    assert (
        a.get(source).status_code
        == a.get(history).status_code
        == a.get(x + "/comparison").status_code
        == 409
    )
    assert a.get(S + receipt["source_id"]).status_code == 409
    assert a.post(z + "/hint", headers=keyed(a)).is_success
    assert a.get(history).status_code == 409
    assert a.get(card + "/versions").status_code == 409
    assert a.get(card + "/versions/" + receipt["version_id"]).status_code == 409
    assert a.post(z + "/hint?leave=true", headers=keyed(a)).is_success
    assert a.get(z).status_code == answer(a, z).status_code == 409
    assert a.get(history).is_success
    assert a.get(card).is_success and len(a.get(C).json()["items"]) == 1
    assert a.get(TODAY).json()["open_attempt_ids"] == []
    assert a.get(card + "/versions").is_success
    z = start("self")
    assert answer(a, z).json()["schedule_effect"] == "unscheduled"
    assert schedule(expected_revision=revision).is_success
    old = start()
    edit = dict(
        NEW,
        mode="revise",
        target_card_id=receipt["entity_id"],
        base_version_id=receipt["version_id"],
    )
    latest = confirm(a, create(a, edit), title="修订").json()["version_id"]
    assert answer(a, old).json()["schedule_effect"] == "stale_version"
    comparison = a.get(old + "/comparison").json()
    assert (
        comparison["current_changed"]
        and comparison["version"]["version_id"] == receipt["version_id"]
    )
    assert answer(a, start()).json()["schedule_effect"] == "advanced"
    revision = check_interval(30, 2)
    assert schedule(expected_revision=revision).is_success
    pending = start()
    archive = {"archived": True, "base_version_id": latest}
    assert (
        a.put(card + "/archive", json=archive, headers=keyed(a)).json()["schedule"]["state"]
        == "paused"
    )
    assert answer(a, pending).json()["schedule_effect"] == "inactive"
    assert a.get(TODAY).json()["reviews"] == []
    with browser() as b:
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        unfinished = start("self")
        assert a.get(TODAY).json()["open_attempt_ids"] == [unfinished.split("/")[-1]]
        assert b.get(TODAY).json()["open_attempt_ids"] == []
        assert b.get(unfinished).status_code == 404
        for path in (x, x + "/comparison", history, source):
            assert b.get(path).status_code == 404
        assert answer(b, x).status_code == 404
    assert a.delete(card, headers=keyed(a)).status_code == 204
    assert a.get(TODAY).json()["open_attempt_ids"] == []
    assert not a.get(old + "/comparison").json()["version_available"]
