import os
import secrets
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def workspace(request):
    compose = Path(__file__).resolve().parents[1] / "deploy/afterread/compose.dev.yaml"
    project = f"afterread-boot-{secrets.token_hex(8)}"
    env = dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1")
    # Never inherit a developer's live model gateway, even if it is exported.
    env.update(AFTERREAD_GATEWAY_CATALOG_URL="", AFTERREAD_GATEWAY_KEY="")
    if getattr(request.module, "MOCK_CATALOG", False):
        env.update(AFTERREAD_GATEWAY_CATALOG_URL="http://127.0.0.1:8787/catalog",
                   AFTERREAD_GATEWAY_KEY="fictional-test-catalog-key")
    for role in ("DB", "MIGRATE", "APP"):
        env[f"AFTERREAD_DEV_{role}_PASSWORD"] = secrets.token_hex(32)
    for service in ("DB", "API", "WEB"):
        env[f"AFTERREAD_DEV_{service}_PORT"] = "0"

    def docker(*args):
        return subprocess.check_output(
            ["docker", "compose", "-p", project, "-f", str(compose), *args],
            encoding="utf-8",
            env=env,
        ).strip()

    assert "web" in docker("config", "--services").splitlines()
    try:
        docker("up", "-d", "--build", "--wait", "--wait-timeout", "90")
        address = docker("port", "web", "80")
        assert address.startswith("127.0.0.1:")
        yield "http://" + address, docker
    finally:
        docker("down", "--volumes", "--rmi", "local")


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        chromium = playwright.chromium
        channel = None if Path(chromium.executable_path).exists() else "chrome"
        browser = chromium.launch(channel=channel)
        try:
            yield browser.new_page()
        finally:
            browser.close()
