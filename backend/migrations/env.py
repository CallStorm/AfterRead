import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from afterread.adapters.postgres import sqlalchemy_url


engine = create_engine(
    sqlalchemy_url(os.environ["AFTERREAD_MIGRATION_URL"]), poolclass=NullPool
)
with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
