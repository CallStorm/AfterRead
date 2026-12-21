"""Per-reader search generations. PostgreSQL owns eligibility and epochs."""

from alembic import op

revision = "0502"
down_revision = "0501"


def upgrade():
    op.execute("""
    CREATE TABLE index_generations(
        reader_id uuid REFERENCES accounts(id),id uuid DEFAULT gen_random_uuid(),
        binding_id uuid REFERENCES model_bindings(id), watermark bigint NOT NULL DEFAULT -1,
        state text NOT NULL CHECK(state IN ('building','active','retired')),
        PRIMARY KEY(reader_id,id), UNIQUE(id)
    );
    CREATE UNIQUE INDEX live_index ON index_generations(reader_id,state) WHERE state!='retired';
    CREATE TABLE projection_changes(
        reader_id uuid REFERENCES accounts(id),seq bigint NOT NULL,source_id uuid,
        PRIMARY KEY(reader_id,seq),FOREIGN KEY(reader_id,source_id) REFERENCES sources(reader_id,id)
    );
    ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check,
        ALTER COLUMN source_id DROP NOT NULL,ALTER COLUMN source_epoch DROP NOT NULL,
        ADD COLUMN generation_id uuid, ADD FOREIGN KEY(reader_id,generation_id) REFERENCES index_generations(reader_id,id),
        ADD CONSTRAINT jobs_kind_check CHECK(kind IN ('thumbnail','cleanup','recognition','rebuild')),
        ADD CONSTRAINT jobs_target CHECK((kind='rebuild' AND generation_id IS NOT NULL AND source_id IS NULL AND source_epoch IS NULL)
          OR (kind!='rebuild' AND generation_id IS NULL AND source_id IS NOT NULL AND source_epoch IS NOT NULL));
    ALTER TABLE index_generations ENABLE ROW LEVEL SECURITY;
    ALTER TABLE projection_changes ENABLE ROW LEVEL SECURITY;
    CREATE POLICY private_index ON index_generations TO afterread_app USING(reader_id=(SELECT current_reader()));
    CREATE POLICY private_changes ON projection_changes TO afterread_app USING(reader_id=(SELECT current_reader()));
    GRANT SELECT,INSERT,UPDATE(state) ON index_generations TO afterread_app;
    GRANT SELECT ON projection_changes TO afterread_app;

    CREATE FUNCTION search_changed() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
    SET search_path=pg_catalog,public,pg_temp AS $$
    DECLARE counter bigint; sid uuid;
    BEGIN
        IF TG_TABLE_NAME='sources' THEN sid:=NEW.id;
        ELSIF TG_TABLE_NAME='content_grants' THEN sid:=NEW.source_id; END IF;
        UPDATE accounts SET projection_seq=projection_seq+1 WHERE id=NEW.reader_id RETURNING projection_seq INTO counter;
        INSERT INTO projection_changes VALUES(NEW.reader_id,counter,sid);
        RETURN NEW;
    END $$;
    CREATE TRIGGER project_source AFTER INSERT OR UPDATE ON sources FOR EACH ROW EXECUTE FUNCTION search_changed();
    CREATE TRIGGER project_grant AFTER INSERT OR UPDATE ON content_grants FOR EACH ROW EXECUTE FUNCTION search_changed();
    CREATE TRIGGER project_progress AFTER INSERT OR UPDATE ON reading_sessions FOR EACH ROW EXECUTE FUNCTION search_changed();
    CREATE TRIGGER project_profile AFTER UPDATE ON profile_items FOR EACH ROW EXECUTE FUNCTION search_changed();
    CREATE TRIGGER project_review AFTER INSERT OR UPDATE ON review_attempts FOR EACH ROW EXECUTE FUNCTION search_changed();

    CREATE FUNCTION available_material(owner_id uuid,model uuid) RETURNS TABLE(
      id uuid,kind text,reading_id uuid,body text,created_at timestamptz,stamp text,dense boolean)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
      WITH RECURSIVE blocked(id) AS (
        SELECT s.id FROM sources s
        LEFT JOIN note_versions v ON v.reader_id=s.reader_id AND v.id=s.note_version_id
        LEFT JOIN notes n ON n.reader_id=v.reader_id AND n.id=v.note_id
        LEFT JOIN reading_sessions rs ON (rs.reader_id,rs.id)=(n.reader_id,n.session_id)
        LEFT JOIN profile_versions p ON (p.reader_id,p.id)=(s.reader_id,s.profile_version_id)
        LEFT JOIN profile_items i ON (i.reader_id,i.id)=(p.reader_id,p.item_id)
        WHERE s.reader_id=owner_id AND (s.invalidated_at IS NOT NULL OR s.deleted_at IS NOT NULL
          OR n.deleted_at IS NOT NULL OR v.purged_at IS NOT NULL
          OR rs.progress_pct>(SELECT x.progress_pct FROM reading_sessions x WHERE x.reader_id=owner_id
              AND x.run_id=n.run_id AND x.progress_pct IS NOT NULL ORDER BY x.occurred_at DESC,x.id DESC LIMIT 1)
          OR i.disabled OR i.deleted_at IS NOT NULL OR EXISTS(SELECT FROM profile_versions pv
            WHERE pv.reader_id=owner_id AND pv.item_id=i.id AND pv.version_no>p.version_no))
        UNION SELECT l.derived_id FROM blocked b JOIN source_links l ON l.basis_id=b.id WHERE l.reader_id=owner_id
      )
      SELECT s.id,CASE WHEN v.id IS NOT NULL THEN 'note_version' WHEN k.id IS NOT NULL THEN 'card_version'
        WHEN m.id IS NOT NULL THEN 'message' WHEN o.id IS NOT NULL THEN 'ocr_version'
        WHEN e.id IS NOT NULL THEN 'practice_event' WHEN a.id IS NOT NULL THEN 'attempt' ELSE 'profile_version' END,
        coalesce(n.run_id,k.run_id,t.run_id,reviewed.run_id),
        coalesce(v.plain_text,k.plain_text,m.body,o.body,e.text,a.answer,p.content->>'statement'),
        s.created_at,s.auth_epoch::text||':'||coalesce(g.id::text,''),g.id IS NOT NULL
      FROM sources s
      LEFT JOIN note_versions v ON (v.reader_id,v.id)=(s.reader_id,s.note_version_id)
      LEFT JOIN notes n ON (n.reader_id,n.id)=(v.reader_id,v.note_id)
      LEFT JOIN card_versions k ON (k.reader_id,k.id)=(s.reader_id,s.card_version_id) AND k.purged_at IS NULL
      LEFT JOIN cards c ON (c.reader_id,c.id)=(k.reader_id,k.card_id)
      LEFT JOIN messages m ON (m.reader_id,m.id)=(s.reader_id,s.message_id) AND m.state='complete' AND m.purged_at IS NULL
      LEFT JOIN threads t ON (t.reader_id,t.id)=(m.reader_id,m.thread_id)
      LEFT JOIN ocr_versions o ON (o.reader_id,o.id)=(s.reader_id,s.ocr_version_id) AND o.purged_at IS NULL
      LEFT JOIN practice_events e ON (e.reader_id,e.id)=(s.reader_id,s.event_id)
      LEFT JOIN review_attempts a ON (a.reader_id,a.id)=(s.reader_id,s.attempt_id) AND a.answered_at IS NOT NULL
      LEFT JOIN card_versions reviewed ON (reviewed.reader_id,reviewed.id)=(a.reader_id,a.card_version_id)
      LEFT JOIN profile_versions p ON (p.reader_id,p.id)=(s.reader_id,s.profile_version_id)
      LEFT JOIN LATERAL (SELECT cg.id FROM content_grants cg WHERE cg.reader_id=owner_id AND cg.source_id=s.id
        AND cg.binding_id=model AND cg.only_run_id IS NULL AND cg.revoked_at IS NULL
        AND (cg.expires_at IS NULL OR cg.expires_at>statement_timestamp()) ORDER BY cg.id LIMIT 1) g ON true
      WHERE s.reader_id=owner_id AND s.searchable AND c.deleted_at IS NULL
        AND NOT EXISTS(SELECT FROM blocked b WHERE b.id=s.id)
        AND NOT EXISTS(SELECT FROM review_attempts q WHERE q.reader_id=owner_id AND q.answered_at IS NULL AND q.left_at IS NULL)
        AND nullif(btrim(coalesce(v.plain_text,k.plain_text,m.body,o.body,e.text,a.answer,p.content->>'statement')),'') IS NOT NULL
    $$;
    REVOKE ALL ON FUNCTION available_material FROM PUBLIC;
    CREATE FUNCTION my_material(model uuid) RETURNS SETOF record LANGUAGE sql STABLE SECURITY DEFINER
      SET search_path=pg_catalog,public,pg_temp AS $$ SELECT * FROM available_material(current_reader(),model) $$;
    REVOKE ALL ON FUNCTION my_material FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION my_material TO afterread_app;

    -- Only classify IDs already supplied by the internal vector store.
    -- Never expose another reader's document list, text or credentials.
    CREATE FUNCTION stale_search_points(generation uuid,points jsonb)
    RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
    DECLARE gen index_generations;
    BEGIN
      SELECT * INTO gen FROM index_generations WHERE id=generation;
      IF NOT FOUND THEN RETURN NULL; END IF;
      IF gen.state='retired' THEN RETURN jsonb_build_object('drop',true); END IF;
      RETURN jsonb_build_object('stale',ARRAY(
        SELECT p.key FROM jsonb_each_text(points) p
        LEFT JOIN available_material(gen.reader_id,gen.binding_id) d ON d.id::text=p.key
        WHERE d.id IS NULL OR p.value NOT IN (d.stamp,d.stamp||'/text')
      ));
    END $$;
    REVOKE ALL ON FUNCTION stale_search_points FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION stale_search_points TO afterread_app;
    CREATE FUNCTION rebuild_step(owner_id uuid,task uuid,revision bigint,delivery bigint,stage text,seen bigint)
    RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
    DECLARE gen index_generations; counter bigint; target model_bindings;
    BEGIN
        IF NOT EXISTS(SELECT FROM oban.oban_jobs q WHERE q.id=delivery
          AND q.worker='afterread.jobs.rebuild.Rebuild' AND q.state='executing'
          AND q.args=jsonb_build_object('reader_id',owner_id,'job_id',task,'version',revision))
          THEN RETURN NULL; END IF;
        PERFORM pg_advisory_xact_lock(301,hashtext(owner_id::text));
        SELECT g.* INTO gen FROM jobs j JOIN index_generations g ON (j.reader_id,j.generation_id)=(g.reader_id,g.id)
          WHERE j.reader_id=owner_id AND j.id=task AND j.version=revision AND j.kind='rebuild'
            AND j.state IN ('queued','running') AND g.state='building' FOR UPDATE OF j;
        IF NOT FOUND THEN RETURN NULL; END IF;
        IF gen.binding_id IS NOT NULL THEN
          SELECT * INTO target FROM model_bindings WHERE id=gen.binding_id AND enabled AND purpose='embedding'
            AND id=coalesce((SELECT binding_id FROM model_preferences WHERE reader_id=owner_id AND purpose='embedding'),
              (SELECT binding_id FROM model_defaults WHERE purpose='embedding'));
          IF NOT FOUND THEN stage:='fail'; END IF;
        END IF;
        IF stage='fail' OR NOT EXISTS(SELECT FROM accounts WHERE id=owner_id AND status='active') THEN
          UPDATE index_generations SET state='retired' WHERE reader_id=owner_id AND id=gen.id;
          UPDATE jobs SET state='failed',error_code='REBUILD_FAILED',updated_at=now() WHERE reader_id=owner_id AND id=task;
          RETURN NULL;
        END IF;
        SELECT projection_seq INTO counter FROM accounts WHERE id=owner_id AND status='active';
        IF stage='switch' THEN
          SELECT projection_seq INTO counter FROM accounts WHERE id=owner_id AND status='active' FOR UPDATE;
        END IF;
        IF NOT FOUND THEN RETURN NULL; END IF;
        IF stage='switch' AND seen=counter THEN
          UPDATE index_generations SET state='retired' WHERE reader_id=owner_id AND state='active';
          UPDATE index_generations SET state='active',watermark=counter WHERE reader_id=owner_id AND id=gen.id;
          UPDATE jobs SET state='done',done_count=1,updated_at=now() WHERE reader_id=owner_id AND id=task;
          DELETE FROM projection_changes WHERE reader_id=owner_id AND seq<=counter;
          RETURN jsonb_build_object('done',true);
        END IF;
        UPDATE jobs SET state='running',attempts=attempts+(state='queued')::int,updated_at=now()
          WHERE reader_id=owner_id AND id=task;
        RETURN jsonb_build_object('id',gen.id,'seq',counter,'alias',target.alias,'dimensions',target.dimensions,
          'recipient',target.recipient,'revision',target.revision,
          'rows',coalesce((SELECT jsonb_agg(to_jsonb(x)) FROM available_material(owner_id,gen.binding_id) x),'[]'));
    END $$;
    REVOKE ALL ON FUNCTION rebuild_step FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION rebuild_step TO afterread_app;
    """)


def downgrade():
    op.execute("""
    DROP FUNCTION rebuild_step,my_material,stale_search_points,available_material;
    DROP FUNCTION search_changed CASCADE;
    DELETE FROM jobs WHERE kind='rebuild';
    ALTER TABLE jobs DROP CONSTRAINT jobs_target,DROP COLUMN generation_id,DROP CONSTRAINT jobs_kind_check,
        ADD CONSTRAINT jobs_kind_check CHECK(kind IN ('thumbnail','cleanup','recognition')),
        ALTER COLUMN source_id SET NOT NULL, ALTER COLUMN source_epoch SET NOT NULL;
    DROP TABLE projection_changes,index_generations;
    """)
