"""The app remains usable while the isolated worker is stopped."""
from io import BytesIO

from PIL import Image
from playwright.sync_api import expect

from .test_readings import begin, button
from .test_session import accounts, submit_login


def test_private_job_progress_after_restart(workspace, accounts, page):
    _, docker = workspace
    begin(page, accounts, "后台任务试读")
    docker("stop", "worker")
    button(page, "任务中心").click()
    page.get_by_label("显示短任务").check()
    expect(page.get_by_text("暂无任务", exact=True)).to_be_visible()
    photo = BytesIO()
    Image.new("RGB", (720, 960), "olive").save(photo, "PNG")
    page.get_by_label("添加图片").set_input_files(
        {"name": "photo.png", "mimeType": "image/png", "buffer": photo.getvalue()}
    )
    expect(page.get_by_text("已上传", exact=True)).to_be_visible()
    button(page, "刷新任务").click()
    expect(page.get_by_text("暂无任务", exact=True)).to_be_visible()
    button(page, "保存笔记").click()
    picture = page.locator("article.note img")
    expect(picture).to_have_count(1)
    job = page.locator(".job").filter(has_text="生成缩略图")
    expect(job).to_have_count(1)
    expect(job.get_by_text("排队中", exact=True)).to_be_visible()
    button(page, "查看详情").click()
    expect(job.get_by_text("已处理", exact=False)).to_be_visible()
    button(page, "暂停任务").click()
    expect(job.get_by_text("已暂停", exact=True)).to_be_visible()
    button(page, "继续任务").click()
    expect(job.get_by_text("排队中", exact=True)).to_be_visible()
    other = page.context.browser.new_page()
    try:
        other.goto(accounts)
        submit_login(other, "peach")
        button(other, "任务中心").click()
        other.get_by_label("显示短任务").check()
        expect(other.get_by_text("暂无任务", exact=True)).to_be_visible()
    finally:
        other.close()
    docker("start", "worker")
    expect(job.get_by_text("已完成", exact=True)).to_be_visible(timeout=45000)
    url = picture.evaluate("img => img.closest('a').href")
    thumbnail = url.replace("variant=original", "variant=thumbnail")
    assert page.request.get(thumbnail).status == 200
    page.reload()
    expect(picture).to_have_count(1)
    picture.scroll_into_view_if_needed()
    picture.evaluate("img => img.decode()")
    assert picture.evaluate("img => img.currentSrc") == thumbnail
    button(page, "任务中心").click()
    page.get_by_label("显示短任务").check()
    page.once("dialog", lambda dialog: dialog.accept())
    button(page, "删除笔记").click()
    expect(picture).to_have_count(0)
    assert page.request.get(url).status == 404
    assert page.request.get(thumbnail).status == 404
    cleanup = page.locator(".job").filter(has_text="清理图片")
    expect(cleanup.get_by_text("已完成", exact=True)).to_be_visible(timeout=45000)
