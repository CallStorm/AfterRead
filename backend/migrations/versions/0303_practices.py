"""Reader-owned practices with immutable event history."""

from alembic import op

revision = "0303"
down_revision = "0302"


def upgrade():
    op.execute("""
        CREATE TABLE practices (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            state text NOT NULL DEFAULT 'planned' CHECK(state IN ('planned','tried','reviewed','stopped')),
            last_seq integer NOT NULL DEFAULT 1 CHECK(last_seq>0),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            next_followup_at timestamptz,
            deleted_at timestamptz,
            PRIMARY KEY(reader_id,id),
            CHECK(state <> 'stopped' OR next_followup_at IS NULL)
        );
        CREATE INDEX practice_due ON practices(reader_id,next_followup_at,id)
            WHERE deleted_at IS NULL AND state<>'stopped';
        CREATE INDEX practice_list ON practices(reader_id,created_at,id);
        CREATE TABLE practice_events (
            reader_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            practice_id uuid NOT NULL,
            seq integer NOT NULL CHECK(seq>0),
            kind text NOT NULL CHECK(kind IN ('plan','amend','attempt','result','not_yet','postpone','stop')),
            occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            text text, expected_result text, next_followup_at timestamptz,
            PRIMARY KEY(reader_id,id),
            FOREIGN KEY(reader_id,practice_id) REFERENCES practices(reader_id,id),
            UNIQUE(reader_id,practice_id,seq),
            CHECK((seq=1)=(kind='plan'))
        );
        ALTER TABLE sources ADD COLUMN event_id uuid,
            ADD FOREIGN KEY(reader_id,event_id) REFERENCES practice_events(reader_id,id),
            ADD UNIQUE(reader_id,event_id),
            DROP CONSTRAINT sources_one_target,
            ADD CONSTRAINT sources_one_target CHECK(
                num_nonnulls(asset_id,note_version_id,card_version_id,attempt_id,event_id)=1);
        CREATE FUNCTION purge_practice_events() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
        BEGIN
            UPDATE practice_events SET text=NULL,expected_result=NULL,next_followup_at=NULL
            WHERE reader_id=NEW.reader_id AND practice_id=NEW.id;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION purge_practice_events FROM PUBLIC;
        CREATE TRIGGER purge_events AFTER UPDATE OF deleted_at ON practices
            FOR EACH ROW WHEN (NEW.deleted_at IS NOT NULL AND OLD.deleted_at IS NULL)
            EXECUTE FUNCTION purge_practice_events();
        GRANT SELECT,INSERT,UPDATE(state,last_seq,next_followup_at,deleted_at) ON practices TO afterread_app;
        GRANT SELECT,INSERT ON practice_events TO afterread_app;
    """)
    for table in ("practices", "practice_events"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY own_rows ON {table} TO afterread_app
                USING(reader_id=(SELECT current_reader()))
                WITH CHECK(reader_id=(SELECT current_reader()));
        """)


def downgrade():
    op.execute("""
        DELETE FROM draft_sources d USING sources s WHERE d.reader_id=s.reader_id
            AND d.source_id=s.id AND s.event_id IS NOT NULL;
        DELETE FROM draft_sources d USING drafts t WHERE (d.reader_id,d.draft_id)=(t.reader_id,t.id)
            AND t.kind='practice';
        DELETE FROM drafts WHERE kind='practice';
        DELETE FROM source_links l USING sources s WHERE l.reader_id=s.reader_id
            AND s.id IN (l.derived_id,l.basis_id) AND s.event_id IS NOT NULL;
        DELETE FROM sources WHERE event_id IS NOT NULL;
        ALTER TABLE sources DROP CONSTRAINT sources_one_target,DROP COLUMN event_id,
            ADD CONSTRAINT sources_one_target CHECK(num_nonnulls(asset_id,note_version_id,card_version_id,attempt_id)=1);
        DROP TABLE practice_events,practices;
        DROP FUNCTION purge_practice_events();
    """)
