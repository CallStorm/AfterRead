"""Card reminders and version-bound answers."""

from alembic import op

revision = "0302"
down_revision = "0301"


def upgrade():
    op.execute("""
        CREATE TABLE review_schedules (
            reader_id uuid NOT NULL,
            card_id uuid NOT NULL,
            state text NOT NULL CHECK(state IN ('active','paused','stopped')),
            next_due_at timestamptz,
            completed_count integer NOT NULL DEFAULT 0 CHECK(completed_count>=0),
            last_answered_at timestamptz,
            revision uuid NOT NULL DEFAULT gen_random_uuid(),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(reader_id,card_id),
            FOREIGN KEY(reader_id,card_id) REFERENCES cards(reader_id,id),
            CHECK(state<>'active' OR next_due_at IS NOT NULL)
        );
        CREATE INDEX review_due ON review_schedules(reader_id,state,next_due_at,card_id);
        CREATE TABLE review_attempts (
            reader_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            card_id uuid NOT NULL,
            card_version_id uuid NOT NULL,
            question text NOT NULL,
            started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            scheduled_for timestamptz,
            schedule_revision uuid,
            hint_used boolean NOT NULL DEFAULT false,
            left_at timestamptz,
            CHECK(left_at IS NULL OR (answered_at IS NULL AND hint_used)),
            answer text,
            answered_at timestamptz,
            schedule_effect text CHECK(schedule_effect IN
                ('advanced','stale_version','already_advanced','unscheduled','inactive')),
            next_due_at timestamptz,
            PRIMARY KEY(reader_id,id),
            FOREIGN KEY(reader_id,card_id,card_version_id)
                REFERENCES card_versions(reader_id,card_id,id),
            CHECK((scheduled_for IS NULL)=(schedule_revision IS NULL)),
            CHECK(answered_at>=started_at),
            CHECK((answered_at IS NULL)=(answer IS NULL)),
            CHECK((answered_at IS NULL)=(schedule_effect IS NULL))
        );
        CREATE INDEX review_history ON review_attempts(reader_id,card_id,answered_at,id);
        CREATE INDEX review_pending ON review_attempts(reader_id,card_id,started_at)
            WHERE answered_at IS NULL AND left_at IS NULL;
        ALTER TABLE sources ADD COLUMN attempt_id uuid,
            ADD FOREIGN KEY(reader_id,attempt_id) REFERENCES review_attempts(reader_id,id),
            ADD UNIQUE(reader_id,attempt_id),
            DROP CONSTRAINT sources_one_target,
            ADD CONSTRAINT sources_one_target CHECK(
                num_nonnulls(asset_id,note_version_id,card_version_id,attempt_id)=1);
        GRANT SELECT,INSERT,UPDATE(state,next_due_at,completed_count,last_answered_at,
            revision,updated_at) ON review_schedules TO afterread_app;
        GRANT SELECT,INSERT,UPDATE(hint_used,left_at,answer,answered_at,schedule_effect,next_due_at)
            ON review_attempts TO afterread_app;
    """)
    for table in ("review_schedules", "review_attempts"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY own_rows ON {table} TO afterread_app
                USING(reader_id=(SELECT current_reader()))
                WITH CHECK(reader_id=(SELECT current_reader()));
        """)


def downgrade():
    op.execute("""
        DELETE FROM draft_sources d USING sources s WHERE d.reader_id=s.reader_id
            AND d.source_id=s.id AND s.attempt_id IS NOT NULL;
        DELETE FROM source_links l USING sources s WHERE l.reader_id=s.reader_id
            AND s.id IN (l.derived_id,l.basis_id) AND s.attempt_id IS NOT NULL;
        DELETE FROM sources WHERE attempt_id IS NOT NULL;
        ALTER TABLE sources DROP CONSTRAINT sources_one_target, DROP COLUMN attempt_id,
            ADD CONSTRAINT sources_one_target CHECK(num_nonnulls(asset_id,note_version_id,card_version_id)=1);
        DROP TABLE review_attempts,review_schedules;
    """)
