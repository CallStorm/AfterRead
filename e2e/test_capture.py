"""Capture two clipboard images, lose one PUT, recover without duplicating the note."""
from playwright.sync_api import expect

from .test_readings import begin, button
from . import test_session

accounts = test_session.accounts


def capture_pair(accounts, page, title, *, failed_index=1):
    begin(page, accounts, title)
    puts = []
    external = []

    def intercept(route):
        request = route.request
        if not request.url.startswith(accounts + "/"):
            external.append(request.url)
            return route.abort()
        if request.method == "PUT" and request.url.endswith("/content"):
            puts.append(request.url)
            if len(puts) == failed_index + 1:
                return route.abort()
        route.continue_()

    page.route("**/*", intercept)
    editor = page.get_by_role("textbox", name="笔记正文")
    editor.fill("鲜荔枝的时间成本")
    editor.evaluate("""async element => {
      const dt = new DataTransfer()
      for (const color of ['red', 'green']) {
        const c = document.createElement('canvas')
        c.width = c.height = 16
        const g = c.getContext('2d')
        g.fillStyle = color
        g.fillRect(0,0,16,16)
        const blob = await new Promise(resolve => c.toBlob(resolve))
        dt.items.add(new File([blob], color + '.png', {type:'image/png'}))
      }
      element.dispatchEvent(new ClipboardEvent('paste', {clipboardData:dt, bubbles:true, cancelable:true}))
    }""")
    expect(button(page, "重试上传")).to_be_visible()
    expect(page.locator(".uploads").get_by_text("已上传", exact=True)).to_have_count(1, timeout=30000)
    page.get_by_label("稍后思考", exact=True).check()
    button(page, "保存笔记").click()
    expect(button(page, "保存修订")).to_be_visible()
    expect(button(page, "保存修订")).to_be_disabled()
    # Retry only the failed image, even if a later image has already committed.
    with page.expect_response(
        lambda response: response.request.method == "PUT" and response.url == puts[failed_index],
        timeout=60000,
    ) as retried:
        button(page, "重试上传").click()
    assert retried.value.status == 200
    assert retried.value.json()["state"] == "ready"
    expect(page.locator(".attachment img")).to_have_count(2)
    button(page, "保存修订").click()
    note = page.locator("article.note")
    expect(note).to_have_count(1)
    expect(note.get_by_text("第 2 版", exact=True)).to_be_visible()
    return puts, external


def test_capture_retry(accounts, page):
    puts, external = capture_pair(accounts, page, "随录", failed_index=0)
    note = page.locator("article.note")
    button(page, "取消稍后思考").click()
    expect(button(page, "标记稍后思考")).to_be_visible()
    page.reload()
    expect(note).to_have_count(1)
    expect(note.get_by_text("鲜荔枝的时间成本")).to_be_visible()
    images = note.locator("img")
    expect(images).to_have_count(2)
    sources = images.evaluate_all("imgs => imgs.map(i => i.closest('a').href)")
    assert len(set(sources)) == 2 and len(puts) == 3 and puts[2] == puts[0]
    button(page, "历史版本").click()
    expect(page.get_by_text("第 1 版", exact=True)).to_be_visible()
    expect(page.get_by_text("第 3 版", exact=True)).to_have_count(0)
    assert not external
    other = page.context.browser.new_page()
    try:
        other.goto(accounts)
        test_session.submit_login(other, "peach")
        expect(other.get_by_role("heading", name="我的书房")).to_be_visible()
        for src in sources:
            assert other.request.get(src).status == 404
    finally:
        other.close()


def test_capture_image_only_and_private_revisions(accounts, page):
    from io import BytesIO
    from PIL import Image

    begin(page, accounts, "旅途")
    page.set_viewport_size({"width": 375, "height": 760})
    editor = page.get_by_role("textbox", name="笔记正文")
    kind = page.get_by_label("笔记类型")
    kind.select_option("initial")
    photo = BytesIO()
    Image.new("RGB", (62, 40), "peru").save(photo, "PNG")
    page.get_by_label("添加图片").set_input_files(
        {"name": "page.png", "mimeType": "image/png", "buffer": photo.getvalue()}
    )
    expect(page.get_by_text("已上传", exact=True)).to_be_visible()
    expect(button(page, "保存笔记")).to_be_disabled()
    kind.select_option("image")
    button(page, "保存笔记").click()
    note = page.locator("article.note")
    expect(note.locator("img")).to_have_count(1)
    button(page, "编辑").click()
    editor.press("Control+End")
    editor.press("Enter")
    page.keyboard.insert_text("岭南，")
    editor.press("Control+b")
    page.keyboard.insert_text("驿道")
    page.get_by_label("笔记位置").fill("卷二")
    button(page, "保存修订").click()
    expect(note.locator("strong").filter(has_text="驿道")).to_be_visible()
    expect(note.locator(".prose img")).to_have_count(1)
    assert note.locator(".prose").evaluate("""p => Boolean(
        p.querySelector('img').compareDocumentPosition(p.querySelector('strong')) &
        Node.DOCUMENT_POSITION_FOLLOWING)""")
    button(page, "出处与权限").click()
    search = page.get_by_label("允许检索")
    cross = page.get_by_label("允许跨书引用")
    expect(search).not_to_be_checked()
    search.click()
    expect(search).to_be_checked()
    expect(cross).to_be_enabled()
    cross.click()
    expect(cross).to_be_checked()
    search.click()
    expect(search).not_to_be_checked()
    expect(cross).not_to_be_checked()
    page.reload()
    expect(note.get_by_text("卷二")).to_be_visible()
    expect(note.locator("img")).to_have_count(1)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    button(page, "读完本遍").click()
    expect(editor).to_have_count(0)
    button(page, "再读一遍").click()
    button(page, "确认开始").click()
    expect(page.get_by_text("第 2 遍", exact=True)).to_be_visible()
    expect(note).to_have_count(0)
    page.get_by_label("切换遍次").select_option(label="第 1 遍 · 已读完")
    expect(note.get_by_text("卷二")).to_be_visible()
    original = note.locator("img").evaluate("image => image.closest('a').href")
    assert page.request.get(original).status == 200
    page.once("dialog", lambda dialog: dialog.accept())
    button(page, "删除笔记").click()
    expect(note).to_have_count(0)
    assert page.request.get(original).status == 404
