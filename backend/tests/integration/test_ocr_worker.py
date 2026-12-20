import base64
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
import test_assets
import test_readings
from test_enqueue import run_worker_until_completed
from test_members import keyed, together, invite, activation, ACTIVATE
from test_session import browser, login, token

library = test_readings.library
storage = test_assets.storage


@pytest.fixture
def vision(monkeypatch):
    sent = []
    options = {}

    class Gateway(BaseHTTPRequestHandler):
        def reply(self, data):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        def do_GET(self):
            assert self.path == "/catalog"
            self.reply(
                {
                    "data": [
                        dict(
                            alias="eye",
                            recipient=options.get("recipient", "North"),
                            purpose="vision",
                            revision=1,
                        )
                    ]
                }
            )

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            assert self.headers["Authorization"] == "Bearer mock-key"
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert data["model"] == "eye"
            images = [
                part["image_url"]["url"]
                for message in data["messages"]
                for part in message["content"]
                if part["type"] == "image_url"
            ]
            assert len(images) == 1
            sent.append(base64.b64decode(images[0].split(",")[1]))
            if "during" in options:
                options.pop("during")()
            if options.get("disconnect"):
                return
            self.reply(
                {
                    "choices": [
                        {"message": {"content": "书摘原文"}, "finish_reason": "stop"}
                    ]
                }
            )

    with ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        monkeypatch.setenv(
            "AFTERREAD_GATEWAY_CATALOG_URL",
            f"http://127.0.0.1:{server.server_port}/catalog",
        )
        monkeypatch.setenv("AFTERREAD_GATEWAY_KEY", "mock-key")
        try:
            yield sent, options
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("library", [None, "0402a"], indirect=True)
def test_ocr(library, storage, vision, request):
    a, db = library
    storage[1]()
    sent, options = vision
    model = str(
        db.execute(
            "INSERT INTO model_bindings(purpose,alias,recipient,revision,enabled) VALUES ('vision','eye','North',1,true) RETURNING id"
        ).fetchone()[0]
    )
    db.execute(
        "INSERT INTO model_defaults(purpose,binding_id) VALUES ('vision',%s)", (model,)
    )
    photos = [test_assets.picture(size=(i, 32)) for i in (12, 16, 20)]
    paths = [test_assets.reserve(a, data) for data in photos]
    images = [
        test_assets.upload(a, path, data).json() for path, data in zip(paths, photos)
    ]
    path = paths[1] + "/recognitions"
    source = images[1]["source_id"]
    body = dict(source_id=source, binding_id=model, consent="once")

    def submit(headers=None):
        response = a.post(path, json=body, headers=headers or keyed(a))
        assert response.status_code == 202, response.text
        return "/api/v1/jobs/" + response.json()["job_id"]

    def consume():
        worker = db.execute(
            "SELECT id FROM oban.oban_jobs ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        run_worker_until_completed(db, worker)
        return worker

    def versions():
        return a.get(path).json()["items"]

    assert (
        a.post(
            path, json=body | {"source_id": images[0]["source_id"]}, headers=keyed(a)
        ).status_code
        == 409
    )
    with browser() as b:
        assert b.post(ACTIVATE, json=activation(invite(a)), headers=token(b)).is_success
        login(b, "bob")
        assert b.get(path).status_code == 404
        assert b.post(path, json=body, headers=keyed(b)).status_code == 404
    headers = keyed(a)
    job = submit(headers)
    assert submit(headers) == job
    assert a.get(job).json()["allowed_actions"] == ["cancel"]
    assert len(a.get("/api/v1/grants").json()["items"]) == 1
    consume()
    assert sent == [photos[1]]
    result = a.get(job).json()
    assert result["state"] == "done", result
    first = versions()[0]
    assert (
        first["origin"] == "model" and first["source_id"] == result["result_source_id"]
    )
    assert first["text"] == "书摘原文"
    assert a.get("/api/v1/sources/" + first["source_id"]).json()["basis_ids"] == [
        source
    ]

    def correct(client, text):
        return client.post(
            paths[1] + "/corrections",
            json=dict(base_version_id=first["ocr_version_id"], text=text),
            headers=keyed(client),
        )

    with browser() as second:
        login(second)
        ok, conflict = together(
            lambda: correct(a, "校正一"), lambda: correct(second, "校正二")
        )
        assert (ok.status_code, conflict.status_code) == (201, 409)
    assert [v["origin"] for v in versions()] == ["correction", "model"]
    assert versions()[1] == first
    if request.node.callspec.params["library"] is None:
        options["disconnect"] = True
        job = submit()
        delivery = consume()
        assert a.get(job).json()["state"] == "unknown"
        db.execute(
            "UPDATE oban.oban_jobs SET state='available',scheduled_at=now() WHERE id=%s",
            (delivery,),
        )
        run_worker_until_completed(db, delivery, attempt=2)
        assert len(sent) == 2
        options.clear()
        options["recipient"] = "Changed"
        job = submit()
        consume()
        assert len(sent) == 2 and a.get(job).json()["state"] == "failed"
        options.clear()
        job = submit()
        grant = a.get("/api/v1/grants?source_id=" + source).json()["items"][0]
        options["during"] = lambda: a.delete(
            "/api/v1/grants/" + grant["grant_id"], headers=keyed(a)
        )
        consume()
        assert len(sent) == 3 and len(versions()) == 2
        assert a.get(job).json()["state"] == "cancelled"
        job = submit()
        options["during"] = lambda: a.delete(paths[1], headers=keyed(a))
        consume()
        assert len(sent) == 4 and a.get(path).status_code == 404
        assert a.get(job).json()["state"] == "cancelled"
