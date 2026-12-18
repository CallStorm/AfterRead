import psycopg
from alembic.util import CommandError

from afterread.adapters.postgres import migration_heads


def ready(db_ok: bool, migrations_ok: bool) -> bool:
    return db_ok and migrations_ok


def database_ready(url: str) -> bool:
    if not url:
        return False

    try:
        with psycopg.connect(
            url, connect_timeout=2, options="-c statement_timeout=1000"
        ) as conn:
            # Oban is installed separately. Check table access without reading jobs.
            conn.execute(
                "SELECT 1 FROM oban.oban_jobs, oban.oban_leaders, "
                "oban.oban_producers LIMIT 0"
            )
            versions = conn.execute("SELECT version_num FROM public.alembic_version")
            current = {row[0] for row in versions}
            return ready(True, bool(current) and current == migration_heads())
    except (psycopg.Error, CommandError):
        return False
