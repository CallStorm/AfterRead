from playwright.sync_api import expect
from . import test_session
from .test_readings import begin, button

accounts = test_session.accounts


def test_history(accounts, page):
    begin(page, accounts, "长安的荔枝")
    page.get_by_role("textbox", name="笔记正文").fill("鲜荔枝运输的交接时间")
    button(page, "保存笔记").click()
    note = page.locator("article.note")
    button(note, "出处与权限").click()
    note.get_by_label("允许检索").click()
    expect(note.get_by_label("允许检索")).to_be_checked()
    expect(note.get_by_label("允许跨书引用")).to_be_enabled()
    button(page, "查找本遍记录").click()
    panel = page.locator(".history-search")
    panel.get_by_label("查找内容").fill("荔枝运输")
    button(panel, "查找").click()
    expect(panel.locator(".history-hit")).to_contain_text("交接时间", timeout=15000)
    button(panel, "精确查找").click()
    button(panel, "查找").click()
    expect(panel.get_by_text("精确查找 · 共 1 条")).to_be_visible()
    button(page, "返回书架").click()
    button(page, "查找阅读历史").click()
    panel.get_by_label("查找内容").fill("交接")
    button(panel, "查找").click()
    expect(panel.locator(".history-hit")).to_have_count(1)
    button(panel, "混合检索").click()
    expect(button(panel, "查找")).to_be_disabled()
    panel.get_by_text("管理个人索引").click()
    button(panel, "重建本地全文索引").click()
    expect(panel.get_by_text("已提交重建", exact=False)).to_be_visible()
