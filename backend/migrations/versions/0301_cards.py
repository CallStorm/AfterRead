"""Versioned knowledge and pending decisions."""

from alembic import op

revision = "0301"
down_revision = "0204"


def upgrade():
    op.execute("""
        CREATE TABLE cards (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            archived_at timestamptz,
            deleted_at timestamptz,
            PRIMARY KEY(reader_id,id)
        );
        CREATE INDEX cards_created ON cards(reader_id,created_at,id);
        CREATE TABLE card_versions (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            card_id uuid NOT NULL,
            version_no integer NOT NULL CHECK(version_no>0),
            run_id uuid,
            title text, topics text[], doc jsonb, plain_text text,
            review_question text, change_reason text,
            confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            purged_at timestamptz,
            PRIMARY KEY(reader_id,id),
            UNIQUE(reader_id,card_id,version_no),
            UNIQUE(reader_id,card_id,id),
            FOREIGN KEY(reader_id,card_id) REFERENCES cards(reader_id,id),
            FOREIGN KEY(reader_id,run_id) REFERENCES reading_runs(reader_id,id),
            CHECK(purged_at IS NOT NULL OR (title IS NOT NULL AND doc IS NOT NULL))
        );
        CREATE INDEX versions_run ON card_versions(reader_id,run_id,confirmed_at);
        -- The app may remove a card but cannot rewrite version text directly.
        CREATE FUNCTION purge_card_versions() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
        BEGIN
            UPDATE card_versions SET title=NULL,topics=NULL,doc=NULL,plain_text=NULL,
                review_question=NULL,change_reason=NULL,purged_at=now()
            WHERE reader_id=NEW.reader_id AND card_id=NEW.id;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION purge_card_versions FROM PUBLIC;
        CREATE TRIGGER purge_versions AFTER UPDATE OF deleted_at ON cards
            FOR EACH ROW WHEN (NEW.deleted_at IS NOT NULL AND OLD.deleted_at IS NULL)
            EXECUTE FUNCTION purge_card_versions();
        ALTER TABLE sources ADD COLUMN card_version_id uuid,
            ADD FOREIGN KEY(reader_id,card_version_id) REFERENCES card_versions(reader_id,id),
            ADD UNIQUE(reader_id,card_version_id),
            DROP CONSTRAINT sources_one_target,
            ADD CONSTRAINT sources_one_target CHECK(num_nonnulls(asset_id,note_version_id,card_version_id)=1);
        CREATE TABLE drafts (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            kind text NOT NULL CHECK(kind IN ('knowledge','profile','practice')),
            run_id uuid, target_card_id uuid, base_version_id uuid,
            payload jsonb,
            state text NOT NULL DEFAULT 'pending'
                CHECK(state IN ('pending','deferred','accepted','rejected','invalid')),
            revision uuid NOT NULL DEFAULT gen_random_uuid(),
            result_id uuid, decision_digest text,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            decided_at timestamptz,
            PRIMARY KEY(reader_id,id),
            UNIQUE(reader_id,result_id),
            FOREIGN KEY(reader_id,run_id) REFERENCES reading_runs(reader_id,id),
            FOREIGN KEY(reader_id,target_card_id,base_version_id)
                REFERENCES card_versions(reader_id,card_id,id),
            FOREIGN KEY(reader_id,result_id) REFERENCES sources(reader_id,id),
            CHECK((state='accepted')=(result_id IS NOT NULL)),
            CHECK((target_card_id IS NULL)=(base_version_id IS NULL)),
            CHECK(kind='knowledge' OR target_card_id IS NULL),
            CHECK(state<>'accepted' OR decided_at IS NOT NULL)
        );
        CREATE INDEX drafts_state ON drafts(reader_id,state,created_at,id);
        CREATE TABLE draft_sources (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            draft_id uuid NOT NULL,
            source_id uuid NOT NULL,
            PRIMARY KEY(reader_id,draft_id,source_id),
            FOREIGN KEY(reader_id,draft_id) REFERENCES drafts(reader_id,id),
            FOREIGN KEY(reader_id,source_id) REFERENCES sources(reader_id,id)
        );
        CREATE INDEX drafts_basis ON draft_sources(reader_id,source_id);
        GRANT SELECT,INSERT,UPDATE(archived_at,deleted_at) ON cards TO afterread_app;
        GRANT SELECT,INSERT ON card_versions TO afterread_app;
        GRANT SELECT,INSERT,UPDATE(target_card_id,base_version_id,payload,state,revision,
            result_id,decision_digest,decided_at) ON drafts TO afterread_app;
        GRANT SELECT,INSERT,DELETE ON draft_sources TO afterread_app;
    """)
    for table in ("cards", "card_versions", "drafts", "draft_sources"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            CREATE POLICY own_rows ON {table} TO afterread_app
                USING(reader_id=(SELECT current_reader()))
                WITH CHECK(reader_id=(SELECT current_reader()));
        """)


def downgrade():
    op.execute("""
        DROP TABLE draft_sources,drafts;
        DELETE FROM source_links l USING sources s WHERE l.reader_id=s.reader_id
          AND s.id IN (l.derived_id,l.basis_id) AND s.card_version_id IS NOT NULL;
        DELETE FROM sources WHERE card_version_id IS NOT NULL;
        ALTER TABLE sources DROP CONSTRAINT sources_one_target, DROP COLUMN card_version_id,
            ADD CONSTRAINT sources_one_target CHECK(num_nonnulls(asset_id,note_version_id)=1);
        DROP TABLE card_versions,cards;
        DROP FUNCTION purge_card_versions();
    """)
