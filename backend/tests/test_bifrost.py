import base64
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import asyncio
from uuid import uuid4

import pytest

from afterread.adapters import litellm
from afterread.companion import agent
from afterread.companion.tools import Work
from afterread.jobs.recognize import transcribe


def test_docker_desktop_is_explicit_and_exact(monkeypatch):
    monkeypatch.delenv("AFTERREAD_BIFROST_LOCAL", raising=False)
    url = "http://host.docker.internal:8080/v1/models"
    monkeypatch.setenv("AFTERREAD_GATEWAY_CATALOG_URL", url)
    with pytest.raises(litellm.GatewayUnavailable):
        litellm.endpoint()
    monkeypatch.setenv("AFTERREAD_BIFROST_LOCAL", "1")
    assert litellm.endpoint().geturl() == url
    for invalid in (
        url + "/other",
        url.replace("8080", "8000"),
        url.replace("internal", "internal.example"),
    ):
        monkeypatch.setenv("AFTERREAD_GATEWAY_CATALOG_URL", invalid)
        with pytest.raises(litellm.GatewayUnavailable):
            litellm.endpoint()


@pytest.fixture
def bifrost(tmp_path, monkeypatch):
    calls = []
    rows = [dict(id="demo/reader", owned_by="demo")]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/v1/models"
            calls.append(dict(self.headers))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(dict(data=rows)).encode())

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            calls.append(dict(self.headers))
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert data["model"] == "demo/reader"
            self.send_response(200)
            if not data.get("stream"):
                self.end_headers()
                self.wfile.write(
                    b'{"choices":[{"message":{"content":"OCR"},"finish_reason":"stop"}]}'
                )
                return
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, finish in [
                ({"role": "assistant", "content": "Hello"}, None),
                ({}, "stop"),
            ]:
                frame = dict(
                    id="chatcmpl-test",
                    model=data["model"],
                    object="chat.completion.chunk",
                    created=1,
                    choices=[dict(index=0, delta=delta, finish_reason=finish)],
                )
                self.wfile.write(("data: " + json.dumps(frame) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        key = tmp_path / "bifrost.vk"
        key.write_text("sk-bf-fictional\n")
        mapping = tmp_path / "models.json"
        mapping.write_text(
            json.dumps(
                [
                    dict(id="demo/reader", purpose=p, recipient="demo", revision=1)
                    for p in ("chat", "vision")
                ]
            )
        )
        monkeypatch.setenv(
            "AFTERREAD_GATEWAY_CATALOG_URL",
            f"http://127.0.0.1:{server.server_port}/v1/models",
        )
        monkeypatch.setenv("AFTERREAD_GATEWAY_AUTH", "bifrost")
        monkeypatch.setenv("AFTERREAD_GATEWAY_KEY_FILE", str(key))
        monkeypatch.setenv("AFTERREAD_GATEWAY_BINDINGS_FILE", str(mapping))
        monkeypatch.setenv("AFTERREAD_GATEWAY_KEY", "must-not-use")
        try:
            yield calls, rows, key
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize("auth", ["bifrost", "basic"])
def test_all_channels(bifrost, monkeypatch, auth):
    calls, rows, key = bifrost
    monkeypatch.setenv("AFTERREAD_GATEWAY_AUTH", auth)
    if auth == "basic":
        key.write_text("demo:fictional")
    assert litellm.resolve("demo/reader", "chat", None) == ("chat", "demo", 1)
    assert transcribe("demo/reader", "image/png", b"image") == "OCR"

    async def run():
        async def check():
            pass

        question = uuid4()
        work = Work("demo/reader", "discuss", question, {question: "test"}, check, None)
        return "".join([part async for part in agent.generate(work)])

    assert asyncio.run(run()) == "Hello"
    assert len(calls) == 3
    for row in calls:
        headers = {k.lower(): v for k, v in row.items()}
        if auth == "basic":
            assert (
                headers["authorization"]
                == "Basic " + base64.b64encode(b"demo:fictional").decode()
            )
            assert "x-bf-vk" not in headers
        else:
            assert headers["x-bf-vk"] == "sk-bf-fictional"
            assert "authorization" not in headers


def test_no_fallback_or_unverified_models(bifrost):
    calls, rows, key = bifrost
    for row in [
        [],
        [dict(id="demo/reader", owned_by="other")],
        rows * 2,
        [dict(id="demo/reader", recipient="other")],
    ]:
        rows[:] = row
        with pytest.raises(litellm.UnverifiedBinding):
            litellm.resolve("demo/reader", "chat", None)
    key.unlink()
    with pytest.raises(litellm.GatewayUnavailable):
        litellm._catalog()
    assert len(calls) == 4
