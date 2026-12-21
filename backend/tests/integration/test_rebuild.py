from types import SimpleNamespace
from test_assets import reserve, picture
from afterread.jobs import rebuild as worker
import subprocess
import json
from threading import Thread
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import pytest
import test_readings
from test_members import keyed, invite, activation, ACTIVATE
from test_session import browser, login, token
from test_enqueue import run_worker_until_completed

library = test_readings.library


@pytest.fixture(scope="module")
def qdrant():
    def docker(*args):
        return subprocess.check_output(["docker", *args], text=True).strip()

    cid = docker(
        "run",
        "--rm",
        "-d",
        "-p",
        "127.0.0.1::6333",
        "-e",
        "QDRANT__TELEMETRY_DISABLED=true",
        "qdrant/qdrant:v1.20.0",
    )
    try:
        yield "http://" + docker("port", cid, "6333")
    finally:
        docker("stop", cid)


@pytest.fixture
def gateway(monkeypatch):
    sent = []

    class Handler(BaseHTTPRequestHandler):
        def reply(self, rows):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"data": rows}).encode())

        def do_GET(self):
            self.reply(
                [
                    dict(
                        id="demo",
                        purpose="embedding",
                        dimensions=2,
                        revision=1,
                        recipient="Local",
                    )
                ]
            )

        def do_POST(self):
            assert self.path == "/v1/embeddings"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            sent.extend(body["input"])
            self.reply(
                [dict(index=i, embedding=[1, 0]) for i in range(len(body["input"]))]
            )

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        t = Thread(target=server.serve_forever, daemon=True)
        t.start()
        monkeypatch.setenv(
            "AFTERREAD_GATEWAY_CATALOG_URL",
            f"http://127.0.0.1:{server.server_port}/v1/models",
        )
        monkeypatch.setenv("AFTERREAD_GATEWAY_KEY", "demo")
        try:
            yield sent
        finally:
            server.shutdown()
            t.join()


@pytest.mark.parametrize("library", [None, "0501"], indirect=True)
def test_rebuild(qdrant, library, gateway, monkeypatch):
    monkeypatch.setenv("AFTERREAD_QDRANT_URL", qdrant)
    a, db = library
    base = "/api/v1/"
    model = str(
        db.execute("""INSERT INTO model_bindings(purpose,alias,recipient,revision,dimensions,enabled)
        VALUES ('embedding','demo','Local',1,2,true) RETURNING id""").fetchone()[0]
    )
    db.execute(
        "INSERT INTO model_defaults(purpose,binding_id) VALUES('embedding',%s)",
        (model,),
    )

    def post(client, path, **body):
        r = client.post(base + path, json=body, headers=keyed(client))
        assert r.is_success, r.text
        return r.json()

    def add(client, text, assets=None):
        book = post(client, "books", title="长安的荔枝")
        run = post(client, "books/" + book["book_id"] + "/readings")
        note = post(
            client,
            "readings/" + run["reading_id"] + "/notes",
            kind="thought",
            **({"asset_ids": assets} if assets else {}),
            think_later=False,
            doc={
                "type": "doc",
                "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": text}]}
                ],
            },
        )
        sid = note["source_id"]
        path = base + "sources/" + sid
        r = client.put(
            path + "/visibility",
            headers=keyed(client),
            json=dict(
                expected_revision=client.get(path).json()["revision"],
                searchable=True,
                cross_book=False,
            ),
        )
        assert r.status_code == 200
        return sid, note

    sid, note = add(a, "荔枝运输期限")

    def search(client, mode="bm25", query="荔枝"):
        more = (
            dict(embedding_binding_id=model, consent="once") if mode == "hybrid" else {}
        )
        return post(client, "search", mode=mode, query=query, **more)

    assert search(a, "exact", sid)["total"] == 1
    assert search(a)["items"][0]["source_id"] == sid
    grant = post(a, "grants", binding_id=model, source_ids=[sid])["grants"][0]
    assert not gateway
    with browser() as other:
        assert (
            other.post(
                ACTIVATE, json=activation(invite(a)), headers=token(other)
            ).status_code
            == 200
        )
        login(other, "bob")
        second, _ = add(other, "荔枝路线")
        result = search(other)
        assert [h["source_id"] for h in result["items"]] == [second]

        def rebuild():
            job = post(
                a,
                "index-rebuilds",
                mode="hybrid",
                scope="authorized_sources",
                binding_id=model,
            )
            return base + "jobs/" + job["job_id"]

        def consume():
            delivery = db.execute(
                "SELECT id FROM oban.oban_jobs ORDER BY id DESC LIMIT 1"
            ).fetchone()[0]
            run_worker_until_completed(db, delivery)

        job = rebuild()
        consume()
        info = a.get(job).json()
        assert info["state"] == "done", info
        assert gateway == ["荔枝运输期限"]
        hybrid = search(a, "hybrid", "项目风险")
        assert hybrid["applied"] == "hybrid" and hybrid["items"][0]["source_id"] == sid
        assert search(other) == result
        with monkeypatch.context() as m:
            m.setenv("AFTERREAD_GATEWAY_CATALOG_URL", "http://127.0.0.1:1/v1/models")
            assert search(a, "hybrid")["applied"] == "bm25"
        aid = reserve(a, picture()).split("/")[-1]
        db.execute(
            "INSERT INTO sources(reader_id,asset_id) SELECT reader_id,id FROM assets WHERE id=%s",
            (aid,),
        )
        db.execute("UPDATE assets SET state='ready' WHERE id=%s", (aid,))
        removed, photo = add(a, "荔枝照片交接", [aid])
        first = post(a, "search", mode="exact", query="荔枝", limit=1)
        assert first["total"] == 2 and first["items"][0]["source_id"] == sid
        last = post(a, "search", mode="exact", query="荔枝", cursor=first["next_cursor"])
        assert last["items"][0]["source_id"] == removed and "next_cursor" not in last
        assert search(a, "exact", "不存在")["total"] == 0
        job = rebuild()
        delivery, args = db.execute("""UPDATE oban.oban_jobs SET state='executing'
            WHERE id=(SELECT max(id) FROM oban.oban_jobs WHERE worker='afterread.jobs.rebuild.Rebuild')
            RETURNING id,args""").fetchone()
        save = worker.Collection.save

        def interrupt(index, *batch):
            save(index, *batch)
            raise KeyboardInterrupt

        with monkeypatch.context() as m:
            m.setattr(worker.Collection, "save", interrupt)
            with pytest.raises(KeyboardInterrupt):
                worker.execute(SimpleNamespace(id=delivery, args=args))
        generation = db.execute(
            "SELECT id FROM index_generations WHERE state='building'"
        ).fetchone()[0]
        pending = worker.Collection(generation)
        assert set(pending.inventory()) == {sid, removed}
        assert search(other) == result
        assert (
            a.delete(base + "notes/" + photo["note_id"], headers=keyed(a)).status_code
            == 204
        )
        assert a.get(base + "assets/" + aid).status_code == 404
        assert (
            a.delete(base + "grants/" + grant["grant_id"], headers=keyed(a)).status_code
            == 204
        )
        db.execute(
            "UPDATE oban.oban_jobs SET state='available',scheduled_at=now() WHERE id=%s",
            (delivery,),
        )
        run_worker_until_completed(db, delivery)
        assert set(pending.inventory()) == {sid}
        assert a.get(job).json()["state"] == "done"
        assert search(a, "hybrid")["applied"] == "bm25"
        assert gateway == ["荔枝运输期限", "项目风险", "荔枝运输期限"]
        with monkeypatch.context() as m:
            m.setenv("AFTERREAD_QDRANT_URL", "http://127.0.0.1:1")
            assert search(a, "exact", sid)["total"] == 1
        assert (
            a.delete(base + "notes/" + note["note_id"], headers=keyed(a)).status_code
            == 204
        )
        worker.sweep()
        assert not pending.inventory()
        assert not search(a)["items"]
        assert search(other) == result
