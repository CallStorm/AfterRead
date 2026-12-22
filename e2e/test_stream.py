"""Caddy, browser, Pydantic AI and a loopback-only OpenAI-compatible fixture."""

from playwright.sync_api import expect
from . import test_session
from .test_readings import button
from .test_models import CATALOG

accounts = test_session.accounts
MOCK_CATALOG = True
SERVER = CATALOG.replace("HTTPServer", "ThreadingHTTPServer").replace(
    "    def do_GET",
    """
    def do_POST(self):
        import time
        assert self.path=="/v1/chat/completions"
        assert self.headers["Authorization"]=="Bearer fictional-test-catalog-key"
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"]=="paper" and body["stream"]
        with open("/tmp/requests","a") as f:
            f.write("1")
        prompt=json.loads(next(m["content"] for m in body["messages"] if m["role"]=="user"))
        if prompt["question"]=="停止":
            assert "history" not in prompt and "如何验证" not in str(prompt)
        if prompt["question"]=="拒绝":
            assert "如何验证" in str(prompt["sources"]) and prompt["history"]
        if "拒绝" in body["messages"][-1]["content"]:
            return self.send_error(403)
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        def chunk(data,finish=None):
            msg=dict(id="chatcmpl-test",object="chat.completion.chunk",created=1,model="paper",
                choices=[dict(index=0,delta=data,finish_reason=finish)])
            self.wfile.write(("data: "+json.dumps(msg)+chr(10)*2).encode())
            self.wfile.flush()
        chunk(dict(role="assistant",content="先试"))
        if "停止" in body["messages"][-1]["content"]:
            time.sleep(0.4)
            chunk(dict(content="保留片段"))
            time.sleep(4)
            chunk(dict(content="迟到内容"))
        time.sleep(0.6)
        chunk(dict(content="一小步。"))
        chunk({},"stop")
        self.wfile.write(b"data: [DONE]"+bytes([10,10]))

    def do_GET""",
)


def open_discussion(accounts, workspace, page, server=SERVER):
    _, docker = workspace
    docker("exec", "-d", "-T", "api", "python", "-c", server)
    docker(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "afterread_migrate",
        "-d",
        "afterread_dev",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        """
        WITH model AS (INSERT INTO model_bindings(purpose,alias,recipient,revision,enabled)
        VALUES ('chat','paper','North',1,true) RETURNING id)
        INSERT INTO model_defaults(purpose,binding_id) SELECT 'chat',id FROM model;
    """,
    )
    page.goto(accounts)
    test_session.submit_login(page, "lily")
    panel = page.locator(".companion")
    button(page, "书房讨论").click()
    button(panel, "新建讨论").click()
    return panel


def test_stream(accounts, workspace, page):
    _, docker = workspace
    panel = open_discussion(accounts, workspace, page)
    panel.get_by_label("我的问题").fill("如何验证？")
    panel.get_by_label("仅授权本次问题和选中的文字").check()
    streams = []

    def drop_end(route):
        response = route.fetch(timeout=60000)
        frames = response.text().split("\n\n")
        streams.append(frames)
        route.fulfill(
            response=response,
            body="\n\n".join(f for f in frames if "RUN_FINISHED" not in f) + "\n\n",
        )

    page.route("**/stream", drop_end)
    button(panel, "发送问题").click()
    expect(panel.get_by_text("先试一小步。", exact=True)).to_be_visible(timeout=60000)
    expect(panel.get_by_text("已完成", exact=True)).to_be_visible()
    button(panel, "回答详情").click()
    expect(panel.get_by_text("运行诊断")).to_be_visible()
    expect(panel.get_by_text("生成回答", exact=False)).to_be_visible()
    button(panel, "有帮助").click()
    expect(panel.get_by_text("已记录反馈 · 有帮助")).to_be_visible()
    assert len(streams) == 1 and "RUN_FINISHED" in str(streams)
    page.reload()
    button(page, "书房讨论").click()
    button(panel, "打开讨论").click()
    expect(panel.get_by_text("先试一小步。", exact=True)).to_have_count(1)
    assert len(streams) == 1
    assert docker("exec", "-T", "api", "cat", "/tmp/requests") == "1"
    page.unroute("**/stream", drop_end)
    panel.get_by_text("续聊记忆 · 管理", exact=False).click()
    button(panel, "查看续聊授权").click()
    panel.get_by_role("button", name="持续授权这轮问答给").click()
    expect(panel.get_by_text("已授权给 paper", exact=False)).to_be_visible()
    panel.get_by_label("本次排除这轮").check()
    expect(panel.get_by_text("已选 0 · 排除 2")).to_be_visible()

    def ask(question):
        panel.get_by_label("我的问题").fill(question)
        panel.get_by_label("仅授权本次问题和选中的文字").check()
        button(panel, "发送问题").click()

    ask("停止")
    expect(panel.get_by_text("先试保留片段", exact=True)).to_be_visible(timeout=15000)
    button(panel, "停止回答").click()
    expect(panel.get_by_text("已取消", exact=True)).to_be_visible()
    ask("拒绝")
    expect(panel.get_by_text("未能完成", exact=True)).to_be_visible(timeout=15000)
    expect(panel.get_by_text("迟到内容", exact=False)).to_have_count(0)
    assert docker("exec", "-T", "api", "cat", "/tmp/requests") == "111"
