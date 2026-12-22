"""Reader-private extractive summaries of complete turns."""

from alembic import op

revision = "0503"
down_revision = "0502"
TARGETS = "asset_id,note_version_id,card_version_id,attempt_id,event_id,message_id,ocr_version_id,profile_version_id"


def upgrade():
    op.execute(f"""
    CREATE TABLE summaries(
        reader_id uuid NOT NULL REFERENCES accounts(id), id uuid DEFAULT gen_random_uuid(),
        thread_id uuid NOT NULL, from_seq integer NOT NULL, to_seq integer NOT NULL,
        ai_run_id uuid NOT NULL, body text, created_at timestamptz NOT NULL DEFAULT now(),
        invalidated_at timestamptz,
        PRIMARY KEY(reader_id,id), CHECK(from_seq>0 AND to_seq>=from_seq),
        FOREIGN KEY(reader_id,thread_id) REFERENCES threads(reader_id,id),
        FOREIGN KEY(reader_id,thread_id,ai_run_id) REFERENCES ai_runs(reader_id,thread_id,id)
    );
    CREATE UNIQUE INDEX live_summary ON summaries(reader_id,thread_id,to_seq) WHERE invalidated_at IS NULL;
    ALTER TABLE summaries ENABLE ROW LEVEL SECURITY;
    CREATE POLICY own_summaries ON summaries TO afterread_app USING(reader_id=(SELECT current_reader()));
    GRANT SELECT,INSERT ON summaries TO afterread_app;
    ALTER TABLE sources ADD COLUMN summary_id uuid, ADD UNIQUE(reader_id,summary_id),
        ADD FOREIGN KEY(reader_id,summary_id) REFERENCES summaries(reader_id,id),
        DROP CONSTRAINT sources_one_target, ADD CONSTRAINT sources_one_target
        CHECK(num_nonnulls({TARGETS},summary_id)=1);

    CREATE FUNCTION expire_summaries() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
    SET search_path=pg_catalog,public,pg_temp AS $$
    DECLARE root uuid;
    BEGIN
      IF TG_TABLE_NAME='sources' THEN
        IF NEW.summary_id IS NOT NULL THEN
          UPDATE summaries SET body=NULL, invalidated_at=now()
            WHERE reader_id=NEW.reader_id AND id=NEW.summary_id AND invalidated_at IS NULL;
          RETURN NEW;
        END IF;
        root:=NEW.id;
      ELSE
        root:=NEW.source_id;
      END IF;
      WITH RECURSIVE affected(id) AS (
        SELECT root UNION SELECT l.derived_id FROM source_links l JOIN affected a ON l.basis_id=a.id
        WHERE l.reader_id=NEW.reader_id
      )
      UPDATE sources SET invalidated_at=now(),auth_epoch=auth_epoch+1
        WHERE reader_id=NEW.reader_id AND summary_id IS NOT NULL AND id IN (SELECT id FROM affected)
        AND invalidated_at IS NULL;
      RETURN NEW;
    END $$;
    CREATE TRIGGER forget_source AFTER UPDATE OF invalidated_at,deleted_at,auth_epoch ON sources
      FOR EACH ROW WHEN (NEW.invalidated_at IS NOT NULL OR NEW.deleted_at IS NOT NULL OR NEW.auth_epoch<>OLD.auth_epoch)
      EXECUTE FUNCTION expire_summaries();
    CREATE TRIGGER forget_grant AFTER UPDATE OF revoked_at ON content_grants
      FOR EACH ROW WHEN (OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL)
      EXECUTE FUNCTION expire_summaries();
    """)


def downgrade():
    op.execute(f"""
    DROP FUNCTION expire_summaries CASCADE;
    DELETE FROM source_links WHERE (reader_id,derived_id) IN
        (SELECT reader_id,id FROM sources WHERE summary_id IS NOT NULL);
    DELETE FROM projection_changes WHERE (reader_id,source_id) IN
        (SELECT reader_id,id FROM sources WHERE summary_id IS NOT NULL);
    DELETE FROM sources WHERE summary_id IS NOT NULL;
    ALTER TABLE sources DROP CONSTRAINT sources_one_target,DROP COLUMN summary_id,
        ADD CONSTRAINT sources_one_target CHECK(num_nonnulls({TARGETS})=1);
    DROP TABLE summaries;
    """)
