from playwright.sync_api import expect

from .test_session import accounts, submit_login


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def test_invite_revoke_activate_and_disable(accounts, page):
    member = page.context.browser.new_page(viewport={"width": 375, "height": 740})
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(accounts)
    submit_login(page, "lily")
    expect(page.get_by_role("heading", name="成员管理")).to_be_visible()
    button(page, "邀请成员").click()
    page.get_by_label("成员登录名").fill("pear")
    button(page, "生成邀请").click()
    field = page.get_by_label("邀请码", exact=True)
    expect(field).to_be_visible()
    page.reload()
    row = page.locator(".member").filter(has_text="pear")
    button(row, "撤销邀请").click()
    button(row, "重新邀请").click()
    button(page, "生成邀请").click()
    invitation = field.input_value()
    assert invitation
    button(page, "已保存").click()
    expect(field).to_have_count(0)

    member.goto(accounts)
    button(member, "有邀请码，激活账号").click()
    member.get_by_label("邀请码", exact=True).fill(invitation)
    member.get_by_label("显示名").fill("梨子")
    for label in ("密码", "确认密码"):
        member.get_by_label(label, exact=True).fill("test-only-fictional!")
    button(member, "激活账号").click()
    recovery = member.get_by_label("恢复码", exact=True)
    expect(recovery).to_be_visible()
    assert recovery.input_value() and member.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert member.request.get(accounts + "/api/v1/me/sessions").status == 401
    button(member, "我已保存，返回登录").click()
    expect(recovery).to_have_count(0)
    submit_login(member, "pear")
    expect(member.get_by_role("heading", name="我的书房")).to_be_visible()
    expect(member.get_by_role("heading", name="成员管理")).to_have_count(0)
    page.reload()
    button(row, "停用").click()
    expect(button(row, "启用")).to_be_visible()
    assert member.request.get(accounts + "/api/v1/me/sessions").status == 401
    button(row, "启用").click()
    expect(button(row, "停用")).to_be_visible()
    member.reload()
    submit_login(member, "pear")
    expect(member.get_by_role("heading", name="我的书房")).to_be_visible()
    with page.expect_response(lambda response: response.url.endswith("/actions")) as response:
        button(row, "撤销全部会话").click()
    assert response.value.status == 200
    assert member.request.get(accounts + "/api/v1/me/sessions").status == 401
