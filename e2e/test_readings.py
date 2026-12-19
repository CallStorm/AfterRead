from io import BytesIO

from PIL import Image
from playwright.sync_api import expect

from .test_session import accounts, submit_login


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def begin(page, base, title):
    page.goto(base)
    submit_login(page, "lily")
    button(page, "添加书籍").click()
    page.get_by_label("书名", exact=True).fill(title)
    button(page, "加入想读").click()
    expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    button(page, "开始阅读").click()
    expect(page.get_by_text("第 1 遍", exact=True).first).to_be_visible()


def test_manual_book_progress_and_reread(accounts, page):
    title = "长安的荔枝"
    begin(page, accounts, title)
    page.get_by_label("读到哪里", exact=True).fill("第 86 页")
    page.get_by_label("进度百分比", exact=True).fill("38")
    button(page, "保存进度").click()
    expect(page.get_by_text("第 86 页", exact=False).first).to_be_visible()
    page.reload()
    expect(page.get_by_text("第 86 页", exact=False).first).to_be_visible()
    button(page, "读完本遍").click()
    button(page, "再读一遍").click()
    button(page, "确认开始").click()
    expect(page.get_by_text("第 2 遍", exact=True).first).to_be_visible()
    expect(page.get_by_text("第 86 页", exact=False)).to_have_count(0)
    page.get_by_label("切换遍次").select_option(label="第 1 遍 · 已读完")
    expect(page.get_by_text("第 86 页", exact=False).first).to_be_visible()
    button(page, "返回书架").click()
    expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    page.set_viewport_size({"width": 375, "height": 760})
    expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_wanted_book_edit_and_archive(accounts, page):
    page.goto(accounts)
    submit_login(page, "peach")
    button(page, "添加书籍").click()
    page.get_by_text("从书目查找版本").click()
    page.get_by_label("搜索书目").fill("不存在的书目")
    button(page, "查找").click()
    expect(page.get_by_text("未找到匹配版本", exact=False)).to_be_visible()
    page.get_by_label("书名", exact=True).fill("手记")
    cover = BytesIO()
    Image.new("RGB", (40, 56), "teal").save(cover, "PNG")
    image = {"name": "cover.png", "mimeType": "image/png", "buffer": cover.getvalue()}
    page.get_by_label("上传封面").set_input_files(image)
    expect(page.get_by_text("已上传", exact=True)).to_be_visible()
    page.route("**/api/v1/assets/*", lambda route: route.fulfill(status=503), times=1)
    button(page, "移除").click()
    expect(page.get_by_text("未能完成清理", exact=False)).to_be_visible()
    expect(button(page, "加入想读")).to_be_disabled()
    button(page, "移除").click()
    page.get_by_label("上传封面").set_input_files(image)
    expect(page.get_by_text("已上传", exact=True)).to_be_visible()
    button(page, "加入想读").click()
    expect(button(page, "开始阅读")).to_be_visible()
    expect(page.locator(".book-head img")).to_be_visible()
    button(page, "编辑书籍").click()
    page.get_by_label("书名", exact=True).fill("读书手记")
    button(page, "保存修改").click()
    expect(page.get_by_role("heading", name="读书手记")).to_be_visible()
    button(page, "归档").click()
    expect(button(page, "取消归档")).to_be_visible()
    button(page, "返回书架").click()
    button(page, "已归档").click()
    button(page, "读书手记").click()
    button(page, "取消归档").click()
    expect(button(page, "开始阅读")).to_be_visible()
    page.once("dialog", lambda dialog: dialog.accept())
    button(page, "移除书籍").click()
    expect(button(page, "添加书籍")).to_be_visible()
    expect(button(page, "读书手记")).to_have_count(0)
