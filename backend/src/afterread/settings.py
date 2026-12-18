import os


def database_url() -> str:
    return os.getenv("AFTERREAD_DATABASE_URL", "").strip()
