"""Two independent samples. No gateway, no prefetch of the previous conclusion."""
import pytest
from playwright.sync_api import expect

from .test_capture import capture_pair
from .test_readings import button
from . import test_session

accounts = test_session.accounts


@pytest.mark.parametrize("separate", [False, True])
def test_lychee_offline(accounts, page, separate):
    name = "长安的荔枝" + ("（另建）" if separate else "（修订）")
    old = "先列清路线和期限" + name
    new = "先试最不确定的环节"
    puts, external = capture_pair(accounts, page, name)
    assert len(puts) == 3
    book = page.url.split("#book/")[1]
    api = accounts + "/api/v1"

    def get(path):
        response = page.request.get(api + path)
        assert response.ok
        return response.json()

    dialog = page.get_by_role("dialog")
    button(page, "整理为知识").click()
    dialog.get_by_label("卡片标题").fill(old)
    dialog.get_by_role("textbox", name="我的观点").fill("先列清路线和期限")
    button(dialog, "保存草稿").click()
    button(dialog, "确认入库").click()
    button(dialog, "完成").click()
    button(page, "本遍知识").click()
    card = page.locator("article.knowledge-card").filter(has_text=old)
    button(card, "温习计划").click()
    button(card, "今天温习").click()
    expect(card.locator(".card-history small")).to_contain_text("下次温习")
    note_id = next(c for c in get("/cards")["items"] if c["current"]["title"] == old)["current"]["source_ids"][0]
    images = get("/sources/" + note_id)["basis_ids"]
    assert len(images) == 2
    button(page, "返回书架").click()
    button(page, "开始到期温习").click()
    page.get_by_label("我的回答").fill("先确认期限，再规划路线")
    for source_id in [note_id, *images]:
        assert page.request.get(api + "/sources/" + source_id).status == 409
    assert page.request.get(api + "/attempts/" + page.url.split("#review/")[1] + "/comparison").status == 409
    button(page, "提交回答").click()
    button(page, "对照当时的观点").click()
    expect(page.get_by_text(old, exact=True)).to_be_visible()
    button(page, "回到书房").click()
    original = next(c for c in get("/cards")["items"] if c["current"]["title"] == old)
    schedule = original["schedule"]
    assert schedule["completed_count"] == 1
    button(page, name).click()
    button(page, "本遍知识").click()
    button(card, "制定实践").click()
    action = "排期前列出依赖" + name
    dialog.get_by_label("实践计划").fill(action)
    button(dialog, "保存实践草稿").click()
    button(dialog, "确认实践").click()
    button(dialog, "完成").click()
    button(page, "本书成长").click()
    row = page.locator("article.practice").filter(has_text=action)

    def follow(kind, text=""):
        button(row, "记录回访").click()
        row.get_by_label("回访动作").select_option(kind)
        if text:
            row.get_by_label("回访记录").fill(text)
        if kind == "postpone":
            row.get_by_label("下次回访").fill("2030-02-01T12:00")
        button(row, "保存回访").click()
        expect(row.get_by_text("已保存回访")).to_be_visible()

    follow("postpone")
    follow("not_yet")
    expect(page.get_by_text("共 1 项实践，已尝试 0 项")).to_be_visible()
    button(page, "读完本遍").click()
    button(page, "再读一遍").click()
    button(page, "确认开始").click()
    expect(page.get_by_text("第 2 遍", exact=True)).to_be_visible()
    expect(button(page, "本书成长")).to_have_count(0)
    expect(page.get_by_text(action, exact=True)).to_have_count(0)
    expect(page.get_by_text(old, exact=True)).to_have_count(0)
    expect(page.locator("article.note img")).to_have_count(0)
    page.get_by_label("笔记类型").select_option("initial")
    page.get_by_role("textbox", name="笔记正文").fill(new)
    button(page, "保存笔记").click()
    button(page, "对照上次阅读").click()
    compare = page.locator(".reading-comparison")
    expect(compare.get_by_text(old, exact=True)).to_be_visible()
    expect(compare.get_by_text("鲜荔枝的时间成本").first).to_be_visible()
    button(compare, "以此卡修订").click()
    expect(dialog.get_by_role("textbox", name="我的观点")).to_contain_text(new)
    if separate:
        dialog.get_by_label("另建相关卡片").check()
        dialog.get_by_label("卡片标题").fill("小步验证")
    button(dialog, "保存草稿").click()
    button(dialog, "确认入库").click()
    expect(dialog.get_by_text("已确认第 1 版" if separate else "已确认第 2 版")).to_be_visible()
    button(dialog, "完成").click()
    progress = get("/books/" + book + "/progress")
    assert progress["reading_count"] == 2
    assert progress["card_count"] == (2 if separate else 1)
    path = "/cards/" + original["card_id"]
    current = get(path)
    assert current["schedule"] == schedule
    assert current["current"]["version_no"] == (1 if separate else 2)
    assert get(path + "/answers")["items"][0]["card_version_id"] == original["current"]["version_id"]
    page.route("**/comparisons", lambda route: route.abort())
    button(compare, "刷新对照").click()
    expect(compare.get_by_role("alert")).to_be_visible()
    expect(compare.get_by_text("鲜荔枝的时间成本")).to_have_count(0)
    button(page, "本书成长").click()
    follow("result", "列了依赖，没做试验")
    button(row, "查看依据").click()
    expect(row.get_by_text("先列清路线和期限", exact=True)).to_be_visible()
    button(row, "追溯本版依据").click()
    expect(row.locator("img")).to_have_count(2)
    with page.expect_popup() as popup:
        row.get_by_role("link", name="打开原始版本").last.click()
    source = popup.value
    expect(source.get_by_role("heading", name="原始版本")).to_be_visible()
    expect(source.locator(".evidence img")).to_have_count(2)
    source.close()
    other = page.context.browser.new_page()
    try:
        other.goto(accounts)
        test_session.submit_login(other, "peach")
        expect(button(other, "成长回顾")).to_be_visible()
        assert other.request.get(api + "/books/" + book + "/progress").status == 404
        assert other.request.get(puts[0]).status == 404
    finally:
        other.close()
    assert not external
