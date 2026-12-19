"""Verify the closed-book screen, including network payloads and restored state."""
from playwright.sync_api import expect

from .test_readings import button
from .test_session import accounts, submit_login


def make_card(page, title, point):
    button(page, "知识库").click()
    button(page, "新建草稿").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("卡片标题").fill(title)
    dialog.get_by_role("textbox", name="我的观点").fill(point)
    dialog.get_by_label("温习问题").fill("怎样判断运输方案是否可行？")
    button(dialog, "保存草稿").click()
    button(dialog, "确认入库").click()
    button(dialog, "完成").click()
    return page.locator("article.knowledge-card").filter(has_text=title)


def test_due_safe_question_and_explicit_comparison(accounts, page):
    page.goto(accounts)
    submit_login(page, "lily")
    title = "岭南生鲜路线"
    point = "冷藏与转运耗时必须一起验证"
    card = make_card(page, title, point)
    button(card, "温习计划").click()
    button(card, "今天温习").click()
    expect(card.locator(".card-history small")).to_contain_text("下次温习")
    button(page, "返回书架").click()
    expect(button(page, "开始到期温习")).to_be_visible()
    urls = []
    page.on("request", lambda request: urls.append(request.url) if "/api/v1/" in request.url else None)
    with page.expect_response(lambda r: r.url.endswith("/attempts")) as started:
        button(page, "开始到期温习").click()
    first = started.value.json()
    answer = page.get_by_label("我的回答")
    expect(answer).to_be_visible()
    restore_url = page.url
    expect(page.get_by_text(title, exact=False)).to_have_count(0)
    expect(page.get_by_text(point, exact=False)).to_have_count(0)
    with page.expect_response(lambda r: r.url.endswith("/attempts/" + first["attempt_id"])) as restored:
        page.reload()
    expect(answer).to_be_visible()
    with page.expect_response(lambda r: r.url.endswith("/hint")) as hint:
        button(page, "给我提示").click()
    expect(page.get_by_text("已使用提示", exact=True)).to_be_visible()
    questions = [first, restored.value.json()]
    for url in urls:
        assert "/attempts" in url or url.endswith("/session")
    for payload in [*questions, hint.value.json()]:
        assert all(secret not in str(payload) for secret in (title, point))
    assert all(set(q) == {"attempt_id", "question", "started_at", "hint_used"} for q in questions)
    assert questions[0]["attempt_id"] == questions[-1]["attempt_id"]
    answer.fill("先小批量试运。")
    button(page, "提交回答").click()
    expect(page.get_by_text("已推进温习计划", exact=False)).to_be_visible()
    expect(page.get_by_text(point, exact=False)).to_have_count(0)
    button(page, "对照当时的观点").click()
    expect(page.get_by_text(point, exact=True)).to_be_visible()
    button(page, "回到书房").click()
    expect(button(page, "开始到期温习")).to_have_count(0)
    button(page, "知识库").click()
    button(card, "历次回答").click()
    expect(card.get_by_text("先小批量试运。", exact=True)).to_be_visible()
    page.goto(restore_url)
    page.reload()
    expect(page.get_by_text("这道题已经作答", exact=False)).to_be_visible()
    expect(answer).to_have_count(0)


def test_self_review_does_not_create_schedule(accounts, page):
    page.goto(accounts)
    submit_login(page, "peach")
    card = make_card(page, "拆解任务", "先找出约束")
    button(card, "自主温习").click()
    page.get_by_label("我的回答").fill("确认期限，再评估资源。")
    button(page, "提交回答").click()
    expect(page.get_by_text("未改变温习计划", exact=False)).to_be_visible()
    button(page, "回到书房").click()
    expect(button(page, "开始到期温习")).to_have_count(0)


def test_hint_keeps_knowledge_hidden_until_exit(accounts, page):
    page.goto(accounts)
    submit_login(page, "peach")
    title = "先检查约束再出发"
    card = make_card(page, title, "控制实验的时间")
    with page.expect_response(lambda r: r.url.endswith("/attempts")) as created:
        button(card, "自主温习").click()
    attempt = created.value.json()["attempt_id"]
    api = accounts + "/api/v1"
    target = created.value.url.removesuffix("/attempts")
    button(page, "给我提示").click()
    expect(page.get_by_text("已使用提示", exact=True)).to_be_visible()
    assert page.request.get(target).status == 409
    assert page.request.get(target + "/answers").status == 409
    assert title not in page.request.get(api + "/cards").text()
    assert attempt in page.request.get(api + "/today").json()["open_attempt_ids"]
    page.goto(accounts)
    page.reload()
    button(page, "继续温习").click()
    expect(page.get_by_text("已使用提示", exact=True)).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    button(page, "退出温习").click()
    expect(button(page, "知识库")).to_be_visible()
    assert page.request.get(target).status == 200
    assert page.request.get(api + "/attempts/" + attempt).status == 409
    assert page.request.get(target + "/answers").json()["items"] == []
