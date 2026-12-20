from playwright.sync_api import expect

from .test_readings import begin, button
from .test_session import accounts, submit_login


def test_multi_book_practice(accounts, page):
    begin(page, accounts, "长安的荔枝")
    editor = page.get_by_role("textbox", name="笔记正文")
    editor.fill("先用一小批验证路线")
    button(page, "保存笔记").click()
    expect(page.locator("article.note")).to_have_count(1)
    button(page, "返回书架").click()
    button(page, "添加书籍").click()
    page.get_by_label("书名", exact=True).fill("实验手记")
    button(page, "加入想读").click()
    button(page, "开始阅读").click()
    editor.fill("比较两种包装")
    button(page, "保存笔记").click()
    button(page.locator("article.note"), "制定实践").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("实践计划").fill("分别寄出两箱水果")
    button(dialog, "添加依据").click()
    dialog.get_by_label("先用一小批验证路线", exact=False).check()
    dialog.get_by_label("下次回访").fill("2024-01-01T09:00")
    button(dialog, "保存实践草稿").click()
    assert page.request.get(accounts + "/api/v1/practices").json()["items"] == []
    button(dialog, "确认实践").click()
    button(dialog, "完成").click()
    button(page, "返回书架").click()
    button(page, "今日回访").click()
    practice = page.locator("article.practice")
    expect(practice).to_have_count(1)

    def record(kind, text="", date=""):
        if not practice.get_by_label("回访动作").count():
            button(practice, "记录回访").click()
        if kind == "stop":
            page.once("dialog", lambda d: d.accept())
        practice.get_by_label("回访动作").select_option(kind)
        if text:
            practice.get_by_label("回访记录").fill(text)
        if date:
            practice.get_by_label("下次回访").fill(date)
        button(practice, "保存回访").click()
        expect(practice.get_by_text("已保存回访")).to_be_visible()

    record("postpone", date="2025-01-01T09:00")
    record("not_yet")
    expect(page.get_by_text("共 1 项实践，已尝试 0 项")).to_be_visible()
    record("attempt", "两箱都已寄出")
    record("result", "冷藏箱损耗较少")
    expect(page.get_by_text("共 1 项实践，已尝试 1 项")).to_be_visible()
    record("stop")
    button(practice, "回访历史").click()
    expect(practice.get_by_text("冷藏箱损耗较少")).to_be_visible()
    button(page, "返回书架").click()
    expect(button(page, "今日回访")).to_have_count(0)
    for title in ("实验手记", "长安的荔枝"):
        button(page, title).click()
        button(page, "本书成长").click()
        expect(page.get_by_text("共 1 项实践，已尝试 1 项")).to_be_visible()
        expect(page.get_by_text("分别寄出两箱水果")).to_be_visible()
        button(page, "返回书架").click()
    other = page.context.browser.new_page()
    try:
        other.goto(accounts)
        submit_login(other, "peach")
        button(other, "成长回顾").click()
        expect(other.get_by_text("共 0 项实践，已尝试 0 项")).to_be_visible()
    finally:
        other.close()


def test_practice_draft_from_card(accounts, page):
    from .test_review import make_card

    page.goto(accounts)
    submit_login(page, "peach")
    card = make_card(page, "拆解问题", "先验证关键假设")
    button(card, "制定实践").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("实践计划").fill("用样品实际测量")
    dialog.get_by_label("预期结果").fill("获得四组数据")
    button(dialog, "保存实践草稿").click()
    button(dialog, "稍后处理").click()
    button(page, "返回书架").click()
    button(page, "成长回顾").click()
    button(page, "核对实践草稿").click()
    button(dialog, "继续编辑").click()
    dialog.get_by_label("实践计划").fill("每天记录一次测量值")
    button(dialog, "保存实践草稿").click()
    button(dialog, "确认实践").click()
    button(dialog, "完成").click()
    row = page.locator("article.practice")
    expect(row.get_by_text("每天记录一次测量值")).to_be_visible()
    expect(row.get_by_text("获得四组数据", exact=False)).to_be_visible()
    button(row, "查看依据").click()
    expect(row.get_by_text("先验证关键假设")).to_be_visible()
    page.set_viewport_size({"width": 375, "height": 760})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.once("dialog", lambda d: d.accept())
    button(row, "删除实践").click()
    expect(row).to_have_count(0)
