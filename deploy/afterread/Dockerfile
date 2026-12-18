FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.26 /uv /usr/local/bin/uv

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src/ src/
COPY migrations/ migrations/
COPY alembic.ini ./
ENV ALEMBIC_CONFIG=/app/alembic.ini
RUN uv sync --locked --no-dev --no-editable

USER 10001
CMD ["uvicorn", "afterread.api.main:create_app", "--factory", "--no-access-log", "--host", "0.0.0.0", "--port", "8000"]
