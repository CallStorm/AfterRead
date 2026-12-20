"""Reader-scoped conversations and exact version consent."""

from alembic import op

revision = "0402"
down_revision = "0401"
tables = (
    "threads",
    "prompt_versions",
    "ai_runs",
    "messages",
    "content_grants",
    "run_source_choices",
    "run_inputs",
)


def upgrade():
    op.execute("""
    CREATE TABLE threads (
        reader_id uuid NOT NULL REFERENCES accounts(id), id uuid DEFAULT gen_random_uuid(),
        run_id uuid, scope text NOT NULL CHECK(scope IN ('run','library')),
        created_at timestamptz NOT NULL DEFAULT now(), closed_at timestamptz,
        PRIMARY KEY(reader_id,id), FOREIGN KEY(reader_id,run_id) REFERENCES reading_runs(reader_id,id),
        CHECK((scope='run')=(run_id IS NOT NULL))
    );
    CREATE INDEX threads_reading ON threads(reader_id,run_id,created_at);
    CREATE TABLE prompt_versions (
        reader_id uuid NOT NULL REFERENCES accounts(id), id uuid DEFAULT gen_random_uuid(),
        scenario text NOT NULL, version_no integer NOT NULL CHECK(version_no>0), template text,
        created_at timestamptz NOT NULL DEFAULT now(), deleted_at timestamptz,
        PRIMARY KEY(reader_id,id), UNIQUE(reader_id,scenario,version_no)
    );
    CREATE TABLE ai_runs (
        reader_id uuid NOT NULL REFERENCES accounts(id), id uuid DEFAULT gen_random_uuid(),
        thread_id uuid, scenario text NOT NULL, binding_id uuid REFERENCES model_bindings(id),
        initial_note_version_id uuid, attempt_id uuid, prompt_id uuid, template_revision text,
        state text NOT NULL CHECK(state IN ('pending','running','done','failed','cancelled','unknown')),
        started_at timestamptz NOT NULL DEFAULT now(), lease_expires_at timestamptz, finished_at timestamptz,
        PRIMARY KEY(reader_id,id), UNIQUE(reader_id,thread_id,id),
        FOREIGN KEY(reader_id,thread_id) REFERENCES threads(reader_id,id),
        FOREIGN KEY(reader_id,initial_note_version_id) REFERENCES note_versions(reader_id,id),
        FOREIGN KEY(reader_id,attempt_id) REFERENCES review_attempts(reader_id,id),
        FOREIGN KEY(reader_id,prompt_id) REFERENCES prompt_versions(reader_id,id),
        CHECK(thread_id IS NULL OR binding_id IS NOT NULL),
        CHECK((scenario='compare')=(initial_note_version_id IS NOT NULL)),
        CHECK((scenario='review_feedback')=(attempt_id IS NOT NULL)),
        CHECK(state<>'running' OR lease_expires_at IS NOT NULL)
    );
    CREATE INDEX runs_started ON ai_runs(reader_id,started_at);
    CREATE TABLE messages (
        reader_id uuid NOT NULL REFERENCES accounts(id), id uuid DEFAULT gen_random_uuid(),
        thread_id uuid NOT NULL, seq integer NOT NULL CHECK(seq>0),
        speaker text NOT NULL CHECK(speaker IN ('reader','assistant')), body text,
        state text NOT NULL CHECK(state IN ('partial','complete','interrupted')),
        ai_run_id uuid, created_at timestamptz NOT NULL DEFAULT now(), purged_at timestamptz,
        PRIMARY KEY(reader_id,id), UNIQUE(reader_id,thread_id,seq),
        FOREIGN KEY(reader_id,thread_id) REFERENCES threads(reader_id,id),
        FOREIGN KEY(reader_id,thread_id,ai_run_id) REFERENCES ai_runs(reader_id,thread_id,id)
    );
    CREATE INDEX messages_run ON messages(reader_id,ai_run_id);
    ALTER TABLE sources ADD COLUMN message_id uuid, ADD UNIQUE(reader_id,message_id),
        ADD FOREIGN KEY(reader_id,message_id) REFERENCES messages(reader_id,id),
        DROP CONSTRAINT sources_one_target, ADD CONSTRAINT sources_one_target
        CHECK(num_nonnulls(asset_id,note_version_id,card_version_id,attempt_id,event_id,message_id)=1);
    ALTER TABLE drafts ADD COLUMN ai_run_id uuid, ADD FOREIGN KEY(reader_id,ai_run_id) REFERENCES ai_runs(reader_id,id);
    ALTER TABLE jobs ADD COLUMN ai_run_id uuid, ADD FOREIGN KEY(reader_id,ai_run_id) REFERENCES ai_runs(reader_id,id);
    CREATE TABLE content_grants (
        reader_id uuid NOT NULL REFERENCES accounts(id), id uuid DEFAULT gen_random_uuid(),
        source_id uuid NOT NULL, binding_id uuid NOT NULL REFERENCES model_bindings(id),
        only_run_id uuid, batch_id uuid, granted_at timestamptz NOT NULL DEFAULT now(),
        expires_at timestamptz, revoked_at timestamptz, PRIMARY KEY(reader_id,id),
        UNIQUE(reader_id,source_id,id), FOREIGN KEY(reader_id,source_id) REFERENCES sources(reader_id,id),
        FOREIGN KEY(reader_id,only_run_id) REFERENCES ai_runs(reader_id,id),
        CHECK(expires_at IS NULL OR expires_at>granted_at)
    );
    CREATE INDEX grants_source ON content_grants(reader_id,source_id,binding_id,revoked_at);
    CREATE INDEX grants_batch ON content_grants(reader_id,batch_id);
    CREATE TABLE run_source_choices (
        reader_id uuid NOT NULL REFERENCES accounts(id), ai_run_id uuid NOT NULL, source_id uuid NOT NULL,
        choice text NOT NULL CHECK(choice IN ('selected','excluded')),
        PRIMARY KEY(reader_id,ai_run_id,source_id),
        FOREIGN KEY(reader_id,ai_run_id) REFERENCES ai_runs(reader_id,id),
        FOREIGN KEY(reader_id,source_id) REFERENCES sources(reader_id,id)
    );
    CREATE INDEX choices_source ON run_source_choices(reader_id,source_id,ai_run_id);
    CREATE TABLE run_inputs (
        reader_id uuid NOT NULL REFERENCES accounts(id), ai_run_id uuid NOT NULL,
        step_no integer NOT NULL CHECK(step_no>0), source_id uuid NOT NULL, grant_id uuid NOT NULL,
        delivery text NOT NULL CHECK(delivery IN ('pending','responded','cancelled','unknown')),
        created_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY(reader_id,ai_run_id,step_no,source_id),
        FOREIGN KEY(reader_id,ai_run_id) REFERENCES ai_runs(reader_id,id),
        FOREIGN KEY(reader_id,source_id) REFERENCES sources(reader_id,id),
        FOREIGN KEY(reader_id,source_id,grant_id) REFERENCES content_grants(reader_id,source_id,id)
    );
    CREATE INDEX inputs_source ON run_inputs(reader_id,source_id,ai_run_id);
    GRANT UPDATE(revoked_at) ON content_grants TO afterread_app;
    GRANT UPDATE(state,finished_at,lease_expires_at) ON ai_runs TO afterread_app;
    GRANT UPDATE(delivery) ON run_inputs TO afterread_app;
    GRANT UPDATE(body,state,purged_at) ON messages TO afterread_app;
    """)
    for table in tables:
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY own_rows ON {table} TO afterread_app
                USING(reader_id=(SELECT current_reader())) WITH CHECK(reader_id=(SELECT current_reader()));
            GRANT SELECT,INSERT ON {table} TO afterread_app;
        """)


def downgrade():
    # Never silently discard saved discussions.
    op.execute("""
        DO $$ BEGIN IF EXISTS (SELECT FROM threads) OR EXISTS (SELECT FROM content_grants)
        THEN RAISE EXCEPTION 'Back up conversations and grants before downgrade'; END IF; END $$;
        ALTER TABLE jobs DROP COLUMN ai_run_id;
        ALTER TABLE drafts DROP COLUMN ai_run_id;
        ALTER TABLE sources DROP CONSTRAINT sources_one_target,DROP COLUMN message_id,
            ADD CONSTRAINT sources_one_target CHECK(num_nonnulls(asset_id,note_version_id,card_version_id,attempt_id,event_id)=1);
        DROP TABLE run_inputs,run_source_choices,content_grants,messages,ai_runs,prompt_versions,threads;
    """)
