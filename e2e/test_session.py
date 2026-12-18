from playwright.sync_api import expect


def test_two_browsers_revoke_and_logout(workspace, page):
    base, docker = workspace
    docker(
        "run", "--rm", "--no-deps", "-T", "migrate", "python", "-c",
        "from afterread.cli.bootstrap import bootstrap; "
        "bootstrap('lily', '荔枝', 'test-only-fictional!')",
    )
    errors = []
    other = page.context.browser.new_page(viewport={"width": 375, "height": 740})
    for device in [page, other]:
        device.on("pageerror", lambda error: errors.append(str(error)))
        device.goto(base)
        device.get_by_label("登录名", exact=True).fill("lily")
        device.get_by_label("密码", exact=True).fill("test-only-fictional!")
        device.get_by_role("button", name="登录", exact=True).click()
        expect(device.get_by_role("heading", name="我的书房")).to_be_visible()
        expect(device.get_by_text("荔枝", exact=False).first).to_be_visible()
        assert device.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert "__Host-afterread" not in device.evaluate("document.cookie")
        cookie, = [c for c in device.context.cookies() if c["name"] == "__Host-afterread"]
        assert cookie["secure"] and cookie["httpOnly"] and cookie["sameSite"] == "Strict"
        assert device.request.delete(base + "/api/v1/session", headers={"Origin": base}).status == 403

    page.get_by_role("button", name="登录设备", exact=True).click()
    expect(page.get_by_text("当前设备", exact=False).first).to_be_visible()
    revoke = page.get_by_role("button", name="撤销", exact=True)
    with page.expect_response(lambda r: r.request.method == "DELETE" and "/me/sessions/" in r.url) as pending:
        revoke.click()
    assert pending.value.status == 204
    expect(revoke).to_have_count(0)
    assert other.request.get(base + "/api/v1/me/sessions").status == 401
    other.reload()
    expect(other.get_by_label("登录名", exact=True)).to_be_visible()
    page.reload()
    expect(page.get_by_role("heading", name="我的书房")).to_be_visible()
    page.get_by_role("button", name="退出登录", exact=True).click()
    expect(page.get_by_label("登录名", exact=True)).to_be_visible()
    assert page.request.get(base + "/api/v1/me/sessions").status == 401
    assert not errors
