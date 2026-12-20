"""Expire abandoned streams across readers without exposing private data."""

from alembic import op

revision = "0402a"
down_revision = "0402"


def upgrade():
    op.execute("""
    GRANT UPDATE(started_at) ON ai_runs TO afterread_app;
    CREATE INDEX ai_expiry ON ai_runs(lease_expires_at) WHERE state='running';
    CREATE UNIQUE INDEX one_assistant ON messages(reader_id,ai_run_id)
        WHERE speaker='assistant' AND ai_run_id IS NOT NULL;
    CREATE FUNCTION expire_ai_runs() RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path=pg_catalog,public,pg_temp AS $$
        WITH expired AS (
            UPDATE ai_runs SET state='unknown',finished_at=now(),lease_expires_at=NULL
            WHERE state='running' AND lease_expires_at<=clock_timestamp() RETURNING reader_id,id
        ), interrupted AS (
            UPDATE messages m SET state='interrupted' FROM expired x
            WHERE (m.reader_id,m.ai_run_id)=(x.reader_id,x.id) AND m.state='partial'
        ) UPDATE run_inputs i SET delivery='unknown' FROM expired x
        WHERE (i.reader_id,i.ai_run_id)=(x.reader_id,x.id) AND i.delivery='pending';
    $$;
    REVOKE ALL ON FUNCTION expire_ai_runs() FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION expire_ai_runs() TO afterread_app;
    """)


def downgrade():
    op.execute(
        "REVOKE UPDATE(started_at) ON ai_runs FROM afterread_app; DROP FUNCTION expire_ai_runs; DROP INDEX ai_expiry,one_assistant"
    )
