"""Compare delivered tasks with the private FastAPI schema, without serving it."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
SPEC = yaml.safe_load((ROOT / "docs/api/openapi.yaml").read_text(encoding="utf8"))


def implemented_operations() -> set[str]:
    """A task's tests or completion mark require all its operations, even if unregistered."""
    required = set()
    for plan in (ROOT / "docs/superpowers/plans").glob("2026-12-17-m*.md"):
        for task in re.split(r"^### M\d+\.\d+ · ", plan.read_text(encoding="utf8"), flags=re.M)[1:]:
            tests = re.findall(r"`(backend/tests/test_\w+\.py)`", task)
            if "- [x]" in task or any((ROOT / path).exists() for path in tests):
                required.update(re.findall(r"^\| `(\w+)` \| `[^\n]+` \| \d+ \|", task, re.M))
    return required


def fields(document, schema, path=()):
    if "$ref" in schema:
        target = document
        for part in schema["$ref"].split("/")[1:]:
            target = target[part]
        yield from fields(document, target, path)
    for name, child in schema.get("properties", {}).items():
        yield path + (name,)
        yield from fields(document, child, path + (name,))
    if "items" in schema:
        yield from fields(document, schema["items"], path + ("[]",))
    for keyword in ("allOf", "oneOf", "anyOf"):
        for child in schema.get(keyword, []):
            yield from fields(document, child, path)


def operations(document, prefix=""):
    result = {}
    for path, methods in document["paths"].items():
        for method, entry in methods.items():
            name = entry["operationId"]
            assert name not in result, f"Duplicate {name}"
            responses = {
                status: {
                    media: set(fields(document, body["schema"]))
                    for media, body in response.get("content", {}).items()
                }
                for status, response in entry["responses"].items()
                if status.startswith("2")
            }
            result[name] = (method, prefix + path, responses)
    return result


def check_operations(generated, required):
    expected = operations(SPEC, SPEC["servers"][0]["url"])
    actual = operations(generated)
    assert required <= actual.keys(), f"Missing operations: {required - actual.keys()}"
    for name, implementation in actual.items():
        assert name in expected, f"Undocumented operation: {name}"
        assert implementation == expected[name], f"Method, path or response drift: {name}"
