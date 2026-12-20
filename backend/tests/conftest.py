import os
import secrets
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def postgres(monkeypatch):
    """Run a fresh PostgreSQL 17 instance. Never reuse a caller's database."""
    for name in ("AFTERREAD_GATEWAY_AUTH", "AFTERREAD_GATEWAY_KEY_FILE",
                 "AFTERREAD_GATEWAY_BINDINGS_FILE", "AFTERREAD_BIFROST_LOCAL",
                 "AFTERREAD_GATEWAY_KEY", "AFTERREAD_GATEWAY_CATALOG_URL"):
        monkeypatch.delenv(name, raising=False)
    compose = Path(__file__).resolve().parents[2] / "deploy/afterread/compose.dev.yaml"
    project = f"afterread-test-{secrets.token_hex(8)}"
    env = dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1")
    for role in ("DB", "MIGRATE", "APP"):
        env[f"AFTERREAD_DEV_{role}_PASSWORD"] = secrets.token_hex(32)
    for service in ("DB", "API", "WEB"):
        env[f"AFTERREAD_DEV_{service}_PORT"] = "0"

    def docker(*args):
        return subprocess.check_output(
            ["docker", "compose", "-p", project, "-f", str(compose), *args],
            text=True,
            env=env,
        ).strip()

    try:
        docker("up", "-d", "--wait", "--wait-timeout", "45", "postgres")
        address = docker("port", "postgres", "5432")
        assert address.startswith("127.0.0.1:")

        def url(role):
            password = env[f"AFTERREAD_DEV_{role.upper()}_PASSWORD"]
            return f"postgresql://afterread_{role}:{password}@{address}/afterread_dev"

        monkeypatch.setenv("AFTERREAD_DATABASE_URL", url("app"))
        monkeypatch.setenv("AFTERREAD_MIGRATION_URL", url("migrate"))
        monkeypatch.setenv("AFTERREAD_DISPATCH_MODE", "transaction")
        monkeypatch.delenv("ALEMBIC_CONFIG", raising=False)
        yield docker
    finally:
        docker("down", "--volumes")
