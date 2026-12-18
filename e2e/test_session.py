import pytest
from playwright.sync_api import expect


@pytest.fixture(scope="module")
def accounts(workspace):
    base, docker = workspace
    docker(
        "run", "--rm", "--no-deps", "-T", "migrate", "python", "-c",
        "from afterread.cli.bootstrap import bootstrap; "
        "bootstrap('lily', '荔枝', 'test-only-fictional!')",
    )
    docker(
        "exec", "-T", "postgres", "psql", "-U", "afterread_migrate", "-d", "afterread_dev",
        "-v", "ON_ERROR_STOP=1", "-c", """
        INSERT INTO accounts (id, login_name, display_name, role, status, password_hash,
                              recovery_hash, auth_epoch, projection_seq, timezone)
        SELECT gen_random_uuid(), 'peach', '桃子', 'reader', status, password_hash,
               recovery_hash, auth_epoch, 0, timezone FROM accounts WHERE login_name = 'lily'
        """,
    )
    return base


def submit_login(tab, name):
    tab.get_by_label("登录名", exact=True).fill(name)
    tab.get_by_label("密码", exact=True).fill("test-only-fictional!")
    tab.get_by_role("button", name="登录", exact=True).click()


def test_two_browsers_revoke_and_logout(accounts, page):
    base = accounts
    errors = []
    other = page.context.browser.new_page(viewport={"width": 375, "height": 740})
    for device in [page, other]:
        device.on("pageerror", lambda error: errors.append(str(error)))
        device.goto(base)
        submit_login(device, "lily")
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


@pytest.fixture
def shared_page(page):
    context = page.context.browser.new_context()
    try:
        yield context.new_page()
    finally:
        context.close()


def test_delayed_login_cannot_restore_previous_reader(accounts, shared_page):
    page = shared_page
    page.goto(accounts)
    # Chrome applies Set-Cookie before the body is consumed. Delay only the
    # delivery of a genuine parsed body, even if the original request is aborted.
    page.evaluate("""() => {
        const send = window.fetch
        window.fetch = async (url, options) => {
            const response = await send(url, options)
            if (url === '/api/v1/session' && options.method === 'POST') {
                const read = response.json.bind(response)
                response.json = async () => {
                    const data = await read()
                    await new Promise(resolve => {
                        window.releaseLogin = resolve
                        document.documentElement.dataset.held = 'true'
                    })
                    window.cancelled = options.signal.aborted
                    return data
                }
            }
            return response
        }
    }""")
    submit_login(page, "lily")
    page.locator("html[data-held=true]").wait_for(state="attached", timeout=5000)

    other = page.context.new_page()
    other.goto(accounts)
    expect(other.get_by_text("荔枝", exact=False)).to_be_visible()
    other.get_by_role("button", name="退出登录").click()
    for tab in (page, other):
        expect(tab.get_by_label("登录名", exact=True)).to_be_visible()
    other.reload()  # Recheck the current cookie independently of the renewal test.
    submit_login(other, "peach")
    for tab in (page, other):
        expect(tab.get_by_text("桃子", exact=False)).to_be_visible()
    page.evaluate("window.releaseLogin()")
    page.get_by_role("button", name="登录设备").click()
    expect(page.get_by_text("桃子", exact=False)).to_be_visible()
    expect(page.get_by_text("荔枝", exact=False)).to_have_count(0)
    assert page.evaluate("window.cancelled")


def test_tabs_share_new_anonymous_session_after_logout(accounts, shared_page):
    page = shared_page
    page.goto(accounts)
    submit_login(page, "lily")
    expect(page.get_by_text("荔枝", exact=False)).to_be_visible()
    other = page.context.new_page()
    other.goto(accounts)
    expect(other.get_by_text("荔枝", exact=False)).to_be_visible()
    renewals = []

    def record(response):
        if response.url == accounts + "/api/v1/session" and response.request.method == "GET":
            renewals.append(response)

    page.context.on("response", record)
    other.get_by_role("button", name="退出登录").click()
    for tab in (page, other):
        expect(tab.get_by_label("登录名", exact=True)).to_be_visible()
    assert len(renewals) >= 2
    unique = len({response.json()["csrf_token"] for response in renewals})
    assert unique == 1
    submit_login(page, "peach")
    for tab in (page, other):
        expect(tab.get_by_text("桃子", exact=False)).to_be_visible()


def test_foreground_refresh_inherits_pending_logout(accounts, shared_page):
    peer = shared_page
    peer.goto(accounts)
    submit_login(peer, "lily")
    expect(peer.get_by_text("荔枝", exact=False)).to_be_visible()
    tab = peer.context.new_page()
    tab.goto(accounts)
    expect(tab.get_by_text("荔枝", exact=False)).to_be_visible()
    tab.bring_to_front()
    # Re-enter sync exactly once while the first post-logout GET is in flight.
    tab.evaluate("""() => {
        const send = window.fetch
        window.fetch = (url, options) => {
            const response = send(url, options)
            if (url === '/api/v1/session' && options.method === 'GET') {
                window.fetch = send
                document.dispatchEvent(new Event('visibilitychange'))
                window.interrupted = options.signal.aborted
            }
            return response
        }
    }""")
    tab.get_by_role("button", name="退出登录").click()
    expect(tab.get_by_label("登录名", exact=True)).to_be_visible()
    assert tab.evaluate("window.interrupted")
    expect(peer.get_by_label("登录名", exact=True)).to_be_visible()
    expect(peer.get_by_text("荔枝", exact=False)).to_have_count(0)
