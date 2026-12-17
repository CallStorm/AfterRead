# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "openapi-spec-validator==0.9.0",
#   "jsonschema[format]==4.26.0",
#   "PyYAML==6.0.5",
#   "ag-ui-protocol==1.0.0",
#   "pydantic==2.14.4",
# ]
# ///
"""校验同目录的接口评审稿及虚构样例。无需启动服务，也不读取私人资料。"""

import json
import re
from pathlib import Path

import yaml
from ag_ui.core import Event
from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate
from pydantic import TypeAdapter

if not __debug__:
    raise RuntimeError("校验需启用 Python 断言。")
path = Path(__file__).with_name("openapi.yaml")


class Unique(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        record = super().construct_mapping(node, deep)
        assert len(record) == len(node.value), node.start_mark
        return record


spec = yaml.load(path.read_text(encoding="utf8"), Loader=Unique)
validate(spec)
ops = {}
event_adapter = TypeAdapter(Event)
body_examples = 0
event_count = 0


def deref(schema):
    if isinstance(schema, list):
        return [deref(v) for v in schema]
    if isinstance(schema, dict):
        if "$ref" in schema:
            target = spec
            for part in schema["$ref"].split("/")[1:]:
                target = target[part]
            return deref(target)
        return {k: deref(v) for k, v in schema.items()}
    return schema


def check(schema, x, valid=True):
    parser = Draft202012Validator(deref(schema), format_checker=FormatChecker())
    error = next(parser.iter_errors(x), None)
    assert (error is None) == valid, (str(error)[:300], str(x)[:150], str(schema)[:100])


def example(operation, which, variant=None):
    data = ops[operation]
    branch = data["requestBody"] if which == "input" else data["responses"][which]
    js = branch["content"]["application/json"]
    return js["examples"][variant]["value"] if variant else js["example"]


def inspect(items):
    global body_examples, event_count
    for media, entry in items.items():
        values = [ex["value"] for ex in entry.get("examples", {}).values()]
        if "example" in entry:
            values.append(entry["example"])
        for x in values:
            check(entry["schema"], x)
            if media != "text/event-stream":
                body_examples += 1
                continue
            assert x.endswith("\n\n")
            events = []
            for frame in x[:-2].split("\n\n"):
                assert frame.startswith("data: ") and "\n" not in frame
                ev = json.loads(frame[6:])
                check(entry["x-data-schema"], ev)
                event_adapter.validate_python(ev)
                events.append(ev)
                event_count += 1
            types = [ev["type"] for ev in events]
            assert types[0] == "RUN_STARTED" and types[-1] in ("RUN_FINISHED", "RUN_ERROR")
            assert not set(types[1:-1]) & {"RUN_STARTED", "RUN_FINISHED", "RUN_ERROR"}
            message_ids = {e["messageId"] for e in events if "messageId" in e}
            assert len(message_ids) <= 1
            for ev in events:
                if ev.get("name") == "afterread.citation":
                    assert ev["value"]["messageId"] in message_ids
            if types[-1] == "RUN_FINISHED":
                assert events[0]["runId"] == events[-1]["runId"]
                assert events[0]["threadId"] == events[-1]["threadId"]
                assert (
                    types.index("TEXT_MESSAGE_START")
                    < types.index("TEXT_MESSAGE_CONTENT")
                    < types.index("TEXT_MESSAGE_END")
                )
            else:
                assert not any(e.get("name") == "afterread.draft" for e in events)


assert spec["security"] == [{"sessionCookie": []}]
for url, methods in spec["paths"].items():
    for method, op in methods.items():
        key = op["operationId"]
        assert key not in ops
        ops[key] = op
        ps = deref(op.get("parameters", []))
        assert set(re.findall("{(.*?)}", url)) == {p["name"] for p in ps if p["in"] == "path"}
        headers = {p["name"] for p in ps if p["in"] == "header" and p["required"]}
        if method != "get":
            assert "X-CSRF-Token" in headers
        if method != "get" and key not in {
            "login",
            "logout",
            "activateAccount",
            "recoverAccount",
            "changePassword",
            "rotateRecoveryCode",
            "inviteMember",
            "searchEditions",
            "streamRun",
            "compareReadings",
        }:
            assert "Idempotency-Key" in headers, key
        if key in ("getSession", "login", "activateAccount", "recoverAccount"):
            assert op.get("security") == []
        else:
            assert op.get("security", spec["security"]) == spec["security"], key
        assert "reader_id" not in str(deref(op.get("requestBody", {})))
        inspect(op.get("requestBody", {}).get("content", {}))
        for status, value in op["responses"].items():
            response_media = deref(value).get("content", {})
            if status in {"204", "205", "304"} or status.startswith("1"):
                assert not response_media, (key, status, "此状态不允许响应正文")
            inspect(response_media)

for key, media in {
    "readAsset": {"image/png", "image/jpeg", "image/webp"},
    "streamRun": {"text/event-stream"},
    "downloadExport": {"text/markdown", "application/zip"},
}.items():
    success = ops[key]["responses"].get("200", {})
    assert media <= set(deref(success).get("content", {})), (key, "缺少 200 响应或媒体类型")
print(
    "OpenAPI OK, operations / paths / schemas",
    len(ops),
    len(spec["paths"]),
    len(spec["components"]["schemas"]),
)
print("JSON and problem examples", body_examples, "AG-UI events", event_count, flush=True)
if body_examples == 0 or event_count == 0:
    raise ValueError("必须保留接口与流式事件样例。")

# 文档中的操作名及带方法的相对路径也需要与接口定义同步。
guide = (path.parent.parent / "api.md").read_text(encoding="utf8")
names = set(re.findall(r"`([a-z]+[A-Z][a-zA-Z]+)`", guide))
names -= {"threadId", "messageId", "runId", "operationId"}
assert not names.difference(ops), names.difference(ops)
links = re.findall(r"`(GET|POST|PUT|DELETE|PATCH) (/[^ `]+)`", guide)
for method, route in links:
    assert method.lower() in spec["paths"][route], (method, route)
print("Guide operations / paths", len(names), len(links))


def tests():
    one_id = "00000000-0000-4000-8000-000000000001"
    two_id = "00000000-0000-4000-8000-000000000002"
    ts = "2026-12-17T10:00:00+08:00"
    q = example("startAttempt", "201")
    note = example("createNote", "input")
    run = example("prepareRun", "input")
    decision = example("confirmDraft", "input", "revise")
    rev = decision["content"]
    fork = example("confirmDraft", "input", "create")["content"]
    return [
        ("NoteInput", {}, False),
        ("NoteInput", {**note, "asset_ids": []}, False),
        ("NoteInput", {**note, "asset_ids": [one_id, one_id]}, False),
        ("NoteInput", {**note, "reader_id": one_id}, False),
        ("NoteInput", {**note, "kind": "initial"}, False),
        ("NoteInput", {"kind": "initial", "think_later": False, "doc": rev["doc"]}, True),
        ("RunInput", {**run, "messages": []}, False),
        ("RunInput", {**run, "tools": []}, False),
        ("RunInput", {**run, "consent": False}, False),
        ("RunInput", {k: v for k, v in run.items() if k != "initial_note_version_id"}, False),
        ("RunInput", {**run, "scenario": "review_feedback"}, False),
        (
            "RunInput",
            {
                "scenario": "review_feedback",
                "binding_id": one_id,
                "consent": "once",
                "question": "已经答完",
                "attempt_id": two_id,
            },
            True,
        ),
        ("Decision", {**decision, "content": {**rev, "mode": "create"}}, False),
        (
            "Decision",
            {**decision, "content": {k: v for k, v in rev.items() if k != "base_version_id"}},
            False,
        ),
        ("Decision", {**decision, "content": {**fork, "target_card_id": one_id}}, False),
        ("Decision", {"content": fork}, False),
        (
            "Decision",
            {
                "expected_revision": "d1",
                "content": {"kind": "practice", "plan": "记录判断", "source_ids": [one_id]},
            },
            True,
        ),
        (
            "Decision",
            {
                "expected_revision": "d1",
                "content": {"kind": "practice", "plan": "记录判断", "source_ids": []},
            },
            False,
        ),
        ("SafeQuestion", {**q, "answer": "答案"}, False),
        ("SafeQuestion", {**q, "title": "标题"}, False),
        ("SafeQuestion", {**q, "source_ids": [one_id]}, False),
        ("SafeQuestion", {**q, "card_version_id": one_id}, False),
        ("ScheduleEdit", {"state": "active"}, False),
        ("ScheduleEdit", {"state": "active", "next_due_at": ts}, True),
        ("AddEvent", {"kind": "postpone", "occurred_at": ts, "expected_seq": 1}, False),
        (
            "AddEvent",
            {"kind": "stop", "occurred_at": ts, "expected_seq": 1, "next_followup_at": ts},
            False,
        ),
        ("AddEvent", {"kind": "result", "occurred_at": ts, "expected_seq": 1}, False),
        ("AddEvent", {"kind": "not_yet", "occurred_at": ts, "expected_seq": 1}, True),
        (
            "ReadingEvent",
            {
                "type": "CUSTOM",
                "name": "afterread.progress",
                "value": {"stage": "lookup", "round": 3},
            },
            False,
        ),
        ("ReadingEvent", {"type": "TOOL_CALL_ARGS", "toolCallId": "1", "delta": "private"}, False),
        ("ReadingEvent", {"type": "TEXT_MESSAGE_CONTENT", "messageId": two_id, "delta": ""}, False),
        (
            "ReadingEvent",
            {
                "type": "CUSTOM",
                "name": "afterread.draft",
                "value": {"draftId": one_id, "kind": "knowledge", "accepted": True},
            },
            False,
        ),
        (
            "ReadingEvent",
            {"type": "RUN_STARTED", "threadId": one_id, "runId": two_id, "rawEvent": {}},
            False,
        ),
    ]


cases = tests()
for schema, x, positive in cases:
    check(spec["components"]["schemas"][schema], x, positive)
print(
    "Boundary cases",
    len(cases),
    "expected rejected",
    sum(1 for _, _, yes in cases if not yes),
    flush=True,
)
