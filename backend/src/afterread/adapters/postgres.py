import os
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from oban.schema import install_sql
from sqlalchemy import URL, make_url


def sqlalchemy_url(url: str) -> URL:
    return make_url(url).set(drivername="postgresql+psycopg")


def alembic_config() -> Config:
    default = Path(__file__).resolve().parents[3] / "alembic.ini"
    return Config(os.environ.get("ALEMBIC_CONFIG", default))


def migration_heads() -> set[str]:
    return set(ScriptDirectory.from_config(alembic_config()).get_heads())


def migrate() -> None:
    command.upgrade(alembic_config(), "head")
    with psycopg.connect(os.environ["AFTERREAD_MIGRATION_URL"]) as conn:
        conn.execute(install_sql("oban"))
        conn.execute("GRANT SELECT ON public.alembic_version TO afterread_app")
        conn.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA oban "
            "TO afterread_app"
        )


if __name__ == "__main__":
    migrate()
