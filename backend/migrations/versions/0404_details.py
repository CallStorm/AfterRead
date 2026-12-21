"""Keep minimal, expiring measurements separate from durable feedback."""

from alembic import op

revision = "0404"
down_revision = "0403"


def upgrade():
    op.execute("""
    CREATE TABLE diagnostics (
        reader_id uuid NOT NULL, ai_run_id uuid NOT NULL,
        recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        stage text NOT NULL CHECK(stage IN ('prepare','lookup','answer')),
        ordinal int NOT NULL CHECK(ordinal BETWEEN 0 AND 3),
        elapsed_ms bigint NOT NULL CHECK(elapsed_ms>=0),
        candidate_count int CHECK(candidate_count>=0),
        selected_count int CHECK(selected_count>=0),
        truncated boolean,
        in_tokens bigint CHECK(in_tokens>=0), out_tokens bigint CHECK(out_tokens>=0),
        error_code text CHECK(error_code IN ('RUN_INTERRUPTED','GATEWAY_REJECTED')),
        PRIMARY KEY(reader_id,ai_run_id,ordinal),
        FOREIGN KEY(reader_id,ai_run_id) REFERENCES ai_runs(reader_id,id) ON DELETE CASCADE
    );
    CREATE INDEX diagnostics_expiry ON diagnostics(recorded_at);
    CREATE TABLE answer_feedback (
        reader_id uuid NOT NULL, message_id uuid NOT NULL,
        category text NOT NULL CHECK(category IN ('helpful','source_error','irrelevant','spoiler')),
        PRIMARY KEY(reader_id,message_id),
        FOREIGN KEY(reader_id,message_id) REFERENCES messages(reader_id,id) ON DELETE CASCADE
    );
    GRANT UPDATE(category) ON answer_feedback TO afterread_app;
    CREATE FUNCTION purge_diagnostics() RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path=pg_catalog,public,pg_temp AS $$
        DELETE FROM diagnostics WHERE recorded_at<=statement_timestamp()-interval '168 hours';
    $$;
    REVOKE ALL ON FUNCTION purge_diagnostics() FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION purge_diagnostics() TO afterread_app;
    """)
    for table in ("diagnostics", "answer_feedback"):
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_rows ON {table} TO afterread_app
            USING(reader_id=(SELECT current_reader())) WITH CHECK(reader_id=(SELECT current_reader()));
        GRANT SELECT,INSERT ON {table} TO afterread_app;
        """)


def downgrade():
    op.execute(
        "DROP FUNCTION purge_diagnostics(); DROP TABLE diagnostics,answer_feedback"
    )
