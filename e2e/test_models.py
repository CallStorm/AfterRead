"""Exercise application-side preferences through Caddy, without a real gateway."""

from playwright.sync_api import expect

from . import test_session
from .test_readings import button

accounts = test_session.accounts
MOCK_CATALOG = True

CATALOG = """
import json
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer

class Catalog(BaseHTTPRequestHandler):
    def do_GET(self):
        if Path("/tmp/offline").exists():
            return self.send_error(503)
        if self.path != "/catalog" or self.headers.get("Authorization") != "Bearer fictional-test-catalog-key":
            return self.send_error(403)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"data": [
            dict(alias=a, purpose="chat", recipient=r, revision=1)
            for a, r in [("paper", "North"), ("ink", "South")]
        ]}).encode())

HTTPServer(("127.0.0.1", 8787), Catalog).serve_forever()
"""


def test_models(accounts, workspace, page):
    _, docker = workspace
    docker("exec", "-d", "-T", "api", "python", "-c", CATALOG)
    external = []

    def visit(tab, name):
        tab.on(
            "request",
            lambda request: external.append(request.url)
            if not request.url.startswith(accounts + "/")
            else None,
        )
        tab.goto(accounts)
        test_session.submit_login(tab, name)
        button(tab, "模型偏好").click()
        return tab.locator("#models")

    admin = visit(page, "lily")
    expect(admin.get_by_text("尚未登记模型")).to_be_visible()
    admin.get_by_label("网关别名").fill("paper")
    admin.get_by_label("接收方", exact=True).fill("South")
    button(admin, "核验并登记").click()
    expect(admin.get_by_role("alert")).to_contain_text("不匹配")
    expect(admin.get_by_role("article")).to_have_count(0)

    def register(alias, recipient):
        admin.get_by_label("网关别名").fill(alias)
        admin.get_by_label("接收方", exact=True).fill(recipient)
        button(admin, "核验并登记").click()
        row = admin.get_by_role("article").filter(has_text=alias)
        button(row, "启用").click()
        expect(button(row, "停用")).to_be_enabled()
        return row

    first = register("paper", "North")
    button(first, "设为系统默认").click()
    expect(first.get_by_text("系统默认", exact=True)).to_be_visible()
    second = register("ink", "South")
    other = page.context.browser.new_page()
    try:
        reader = visit(other, "peach")
        expect(reader.get_by_label("网关别名")).to_have_count(0)
        choice = reader.get_by_role("article").filter(has_text="South")
        button(choice, "选为我的偏好").click()
        expect(choice.get_by_text("我的偏好", exact=True)).to_be_visible()
        expect(second.get_by_text("我的偏好", exact=True)).to_have_count(0)
        button(second, "停用").click()
        expect(button(second, "启用")).to_be_enabled()
        button(reader, "刷新目录").click()
        expect(
            reader.get_by_text("我的偏好已停用，请重新选择或恢复系统默认。")
        ).to_be_visible()
        button(reader, "恢复系统默认").click()
        expect(reader.get_by_text("我的偏好", exact=True)).to_have_count(0)
        for tab in (page, other):
            res = tab.request.get(accounts + "/api/v1/models")
            assert res.ok and "fictional-test-catalog-key" not in res.text()
            assert "fictional-test-catalog-key" not in tab.content()
    finally:
        other.close()
    docker(
        "exec",
        "-T",
        "api",
        "python",
        "-c",
        "from pathlib import Path; Path('/tmp/offline').touch()",
    )
    admin.get_by_label("网关别名").fill("unavailable")
    admin.get_by_label("接收方", exact=True).fill("North")
    button(admin, "核验并登记").click()
    expect(admin.get_by_role("alert")).to_contain_text("检查网关目录")
    button(page, "添加书籍").click()
    page.get_by_label("书名", exact=True).fill("断网试读")
    button(page, "加入想读").click()
    button(page, "开始阅读").click()
    page.get_by_role("textbox", name="笔记正文").fill("网关离线时的原话")
    button(page, "保存笔记").click()
    expect(page.locator("article.note")).to_contain_text("网关离线时的原话")
    page.reload()
    expect(page.locator("article.note")).to_contain_text("网关离线时的原话")
    assert not external
