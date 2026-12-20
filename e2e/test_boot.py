from uuid import UUID


def test_proxy_boundaries(workspace, page):
    base, _ = workspace
    for path in ("/health/live", "/docs", "/redoc", "/openapi.json", "/health/ready/debug"):
        assert page.request.get(base + path).status == 404
    for path in ("/api/v1", "/api/v1/missing", "/api/v1/ai-runs/abc/stream/missing"):
        response = page.request.post(base + path)
        assert response.status == 404
        assert response.headers["content-type"] == "application/problem+json"
    # The stream route is live. Origin and CSRF checks precede run lookup.
    for run in ("abc", "00000000-0000-4000-8000-000000000001"):
        response = page.request.post(f"{base}/api/v1/ai-runs/{run}/stream")
        assert response.status == 403
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["code"] == "CSRF_INVALID"
    assert page.request.get(base + "/health/ready").body() == b""


def test_boot_and_retry(workspace, page):
    base, docker = workspace
    errors = []
    requests = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: requests.append(request.url))

    page.goto(base)
    ready = page.get_by_role("heading", name="书房已就绪")
    ready.wait_for()
    assert page.locator("main img").evaluate("(img) => img.naturalWidth > 0")
    page.set_viewport_size({"width": 375, "height": 740})
    page.reload()
    ready.wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    docker("stop", "postgres")
    with page.expect_response(base + "/health/ready") as pending:
        page.get_by_role("button", name="刷新状态").click()
    response = pending.value
    assert response.status == 503
    request_id = response.json()["request_id"]
    assert UUID(request_id).version == 4
    page.get_by_text(request_id[:8], exact=False).wait_for()
    retry = page.get_by_role("button", name="重试")
    retry.wait_for()
    docker("up", "-d", "--wait", "--wait-timeout", "45", "postgres")
    retry.press("Enter")
    ready.wait_for()
    assert not page.get_by_text(request_id[:8], exact=False).count()
    assert all(url.startswith(base + "/") for url in requests)
    assert not errors


def test_unexpected_page_is_not_ready(workspace, page):
    base, _ = workspace
    # A misrouted probe can serve the SPA with status 200.
    page.route(base + "/health/ready", lambda route: route.fulfill(
        status=200, content_type="text/html", body="<p>private</p>"
    ), times=1)
    page.goto(base)
    retry = page.get_by_role("button", name="重试")
    retry.wait_for(timeout=5000)
    assert "private" not in page.locator("main").inner_text()
    retry.press("Enter")
    page.get_by_role("heading", name="书房已就绪").wait_for()
    assert page.locator("button:focus").count() == 1
