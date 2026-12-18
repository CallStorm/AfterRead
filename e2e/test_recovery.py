from playwright.sync_api import expect

from .test_members import button
from .test_session import accounts, submit_login

INITIAL = "test-only-fictional!"
CHANGED = "test-only-second-password"
RESET = "test-only-recovered-password"


def field(tab, label):
    return tab.get_by_label(label, exact=True)


def login(tab, password):
    field(tab, "登录名").fill("lily")
    field(tab, "密码").fill(password)
    button(tab, "登录").click()


def new_password(tab, value):
    for label in ("新密码", "确认新密码"):
        field(tab, label).fill(value)


def check_private(data, *secrets):
    if any(secret in data for secret in secrets):
        raise AssertionError("发现持久化或记录的凭据")


def receipt(tab):
    control = field(tab, "恢复码")
    expect(control).to_have_attribute("readonly", "")
    code = control.input_value()
    assert len(code) >= 22
    assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
    storage = str(tab.context.storage_state(indexed_db=True))
    storage += tab.evaluate("JSON.stringify([sessionStorage, history.state, location.href])")
    check_private(storage, code, INITIAL, CHANGED, RESET)
    return code


def test_two_windows_use_one_recovery_code(accounts, workspace, page):
    _, docker = workspace
    browser = page.context.browser
    second = browser.new_page()
    devices = accounts + "/api/v1/me/sessions"
    session = accounts + "/api/v1/session"
    for tab in (page, second):
        tab.goto(accounts)
        submit_login(tab, "lily")
        expect(button(tab, "换发恢复码")).to_be_visible()
    owner = page.request.get(session).json()["account"]
    button(page, "换发恢复码").click()
    field(page, "当前密码").fill("wrong")
    button(page, "确认换发").click()
    expect(page.get_by_role("alert")).to_be_visible()
    field(page, "当前密码").fill(INITIAL)
    button(page, "确认换发").click()
    original = receipt(page)
    button(page, "我已保存").click()
    expect(field(page, "恢复码")).to_have_count(0)

    button(page, "修改密码").click()
    field(page, "当前密码").fill(INITIAL)
    new_password(page, CHANGED)
    button(page, "确认修改").click()
    expect(button(page, "登录")).to_be_visible()
    for tab in (page, second):
        assert tab.request.get(devices).status == 401
        tab.reload()
        login(tab, CHANGED)
        expect(button(tab, "修改密码")).to_be_visible()

    # Release the two real browser requests together without altering their bodies.
    pending = []

    def hold(route):
        pending.append(route)
        if len(pending) == 2:
            for request in pending:
                request.continue_()

    left, right = [browser.new_page(viewport={"width": 375, "height": 740}) for _ in range(2)]
    endpoint = accounts + "/api/v1/recoveries"
    for tab in (left, right):
        tab.route(endpoint, hold, times=1)
        tab.goto(accounts)
        button(tab, "忘记密码").click()
        field(tab, "登录名").fill("lily")
        field(tab, "恢复码").fill(original)
        new_password(tab, RESET)

    with left.expect_response(endpoint) as first, right.expect_response(endpoint) as other:
        button(left, "重置密码").click()
        button(right, "重置密码").click()
    assert sorted([first.value.status, other.value.status]) == [200, 409]
    for response in (first.value, other.value):
        assert response.headers["cache-control"] == "no-store"
    winner, loser = (left, right) if first.value.status == 200 else (right, left)
    expect(loser.get_by_role("alert")).to_be_visible()
    fresh = receipt(winner)
    assert fresh != original
    winner.bring_to_front()
    with winner.expect_response(session):
        winner.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert receipt(winner) == fresh
    for tab in (page, second, winner, loser):
        assert tab.request.get(devices).status == 401
    button(winner, "我已保存，返回登录").click()
    expect(field(winner, "恢复码")).to_have_count(0)
    login(winner, CHANGED)
    expect(winner.get_by_role("alert")).to_be_visible()
    login(winner, RESET)
    expect(button(winner, "修改密码")).to_be_visible()
    assert winner.request.get(session).json()["account"] == owner
    winner.reload()
    expect(button(winner, "修改密码")).to_be_visible()
    expect(field(winner, "恢复码")).to_have_count(0)
    logs = docker("logs", "--no-color", "web", "api", "postgres")
    check_private(logs, original, fresh, INITIAL, CHANGED, RESET)
