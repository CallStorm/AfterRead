import psycopg


def ready(db_ok: bool, migrations_ok: bool) -> bool:
    return db_ok and migrations_ok


def database_ready(url: str) -> bool:
    if not url:
        return False

    try:
        with psycopg.connect(
            url, connect_timeout=2, options="-c statement_timeout=1000"
        ) as conn:
            version_table = conn.execute(
                "SELECT to_regclass('public.alembic_version')"
            ).fetchone()[0]
            # No migrations yet. Only an absent or empty version table is current.
            migrations_ok = version_table is None or not conn.execute(
                "SELECT version_num FROM public.alembic_version LIMIT 1"
            ).fetchone()
            return ready(True, migrations_ok)
    except psycopg.Error:
        return False
