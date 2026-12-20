"""Single-image grants, one-shot delivery and immutable transcription versions."""

from alembic import op

revision = "0403"
down_revision = "0402a"


def upgrade():
    op.execute("""
    CREATE TABLE ocr_versions(
        reader_id uuid NOT NULL REFERENCES accounts(id), id uuid DEFAULT gen_random_uuid(),
        asset_id uuid NOT NULL, version_no int NOT NULL CHECK(version_no>0),
        origin text NOT NULL CHECK(origin IN ('model','correction')), ai_run_id uuid, body text,
        created_at timestamptz NOT NULL DEFAULT now(), purged_at timestamptz,
        PRIMARY KEY(reader_id,id), UNIQUE(reader_id,asset_id,version_no),
        FOREIGN KEY(reader_id,asset_id) REFERENCES assets(reader_id,id),
        FOREIGN KEY(reader_id,ai_run_id) REFERENCES ai_runs(reader_id,id)
    );
    CREATE UNIQUE INDEX ocr_one_result ON ocr_versions(reader_id,ai_run_id) WHERE origin='model';
    ALTER TABLE ocr_versions ENABLE ROW LEVEL SECURITY;
    CREATE POLICY own_rows ON ocr_versions TO afterread_app
        USING(reader_id=(SELECT current_reader())) WITH CHECK(reader_id=(SELECT current_reader()));
    GRANT SELECT,INSERT,UPDATE(body,purged_at) ON ocr_versions TO afterread_app;
    ALTER TABLE sources ADD COLUMN ocr_version_id uuid, ADD UNIQUE(reader_id,ocr_version_id),
        ADD FOREIGN KEY(reader_id,ocr_version_id) REFERENCES ocr_versions(reader_id,id),
        DROP CONSTRAINT sources_one_target, ADD CONSTRAINT sources_one_target CHECK(
        num_nonnulls(asset_id,note_version_id,card_version_id,attempt_id,event_id,message_id,ocr_version_id)=1);
    ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check,
        ADD CONSTRAINT jobs_kind_check CHECK(kind IN ('thumbnail','cleanup','recognition')),
        ADD CHECK(kind<>'recognition' OR ai_run_id IS NOT NULL);
    CREATE UNIQUE INDEX active_recognition ON jobs(reader_id,source_id)
        WHERE kind='recognition' AND state IN ('queued','running');

    CREATE FUNCTION ocr_terminal() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $$
    BEGIN
        UPDATE jobs SET state=NEW.state,updated_at=now(),
            error_code=CASE NEW.state WHEN 'unknown' THEN 'DELIVERY_UNKNOWN'
                WHEN 'failed' THEN 'RECOGNITION_FAILED' END,
            done_count=CASE WHEN NEW.state='done' THEN 1 ELSE 0 END
            WHERE reader_id=NEW.reader_id AND ai_run_id=NEW.id AND kind='recognition'
            AND state IN ('queued','running');
        UPDATE run_inputs SET delivery=CASE NEW.state WHEN 'unknown' THEN 'unknown'
            WHEN 'done' THEN 'responded' ELSE 'cancelled' END
            WHERE reader_id=NEW.reader_id AND ai_run_id=NEW.id AND delivery='pending';
        RETURN NEW;
    END $$;
    CREATE TRIGGER ocr_terminal AFTER UPDATE OF state ON ai_runs FOR EACH ROW
        WHEN (NEW.scenario='recognition' AND NEW.state IN ('done','unknown','failed','cancelled'))
        EXECUTE FUNCTION ocr_terminal();

    CREATE FUNCTION vision_batch(owner_id uuid, task uuid, revision bigint, delivery bigint,
        step text, transcription text) RETURNS TABLE(object_key text,media_type text,
        byte_size bigint,sha256 text,alias_name text,recipient_name text,model_revision int)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
    DECLARE
        j jobs; a assets; b model_bindings; r ai_runs; next_version int;
        outcome text; result uuid; derived uuid;
    BEGIN
        IF NOT EXISTS(SELECT FROM oban.oban_jobs q WHERE q.id=delivery
            AND q.worker='afterread.jobs.recognize.Recognize' AND q.state='executing'
            AND q.args=jsonb_build_object('reader_id',owner_id,'job_id',task,'version',revision))
            THEN RETURN; END IF;
        PERFORM pg_advisory_xact_lock(301,hashtext(owner_id::text));
        PERFORM pg_advisory_xact_lock_shared(401,1);
        SELECT * INTO j FROM jobs WHERE reader_id=owner_id AND id=task AND version=revision
            AND kind='recognition' AND state IN ('queued','running') FOR UPDATE;
        IF NOT FOUND THEN RETURN; END IF;
        SELECT * INTO r FROM ai_runs WHERE reader_id=owner_id AND id=j.ai_run_id
            AND scenario='recognition' AND state IN ('pending','running') FOR UPDATE;
        IF NOT FOUND THEN RETURN; END IF;
        IF step='start' AND r.state<>'pending' THEN RETURN; END IF;
        IF step<>'start' AND r.state<>'running' THEN RETURN; END IF;
        SELECT * INTO b FROM model_bindings m WHERE m.id=r.binding_id;
        SELECT x.* INTO a FROM assets x JOIN sources s
            ON (x.reader_id,x.id)=(s.reader_id,s.asset_id)
            JOIN run_inputs i ON (i.reader_id,i.source_id)=(s.reader_id,s.id)
            JOIN content_grants g ON (g.reader_id,g.source_id,g.id)=(i.reader_id,i.source_id,i.grant_id)
            JOIN accounts u ON u.id=x.reader_id
            WHERE x.reader_id=owner_id AND u.status='active' AND x.state='ready'
            AND x.kind='page' AND x.parent_id IS NULL AND s.id=j.source_id AND s.auth_epoch=j.source_epoch
            AND s.deleted_at IS NULL AND s.invalidated_at IS NULL AND i.ai_run_id=r.id AND i.step_no=1
            AND i.delivery='pending' AND g.only_run_id=r.id AND g.binding_id=r.binding_id
            AND g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at>clock_timestamp())
            FOR SHARE OF u,s,g FOR UPDATE OF x;
        IF NOT FOUND OR NOT b.enabled OR b.purpose<>'vision' OR b.id IS DISTINCT FROM coalesce(
            (SELECT binding_id FROM model_preferences WHERE reader_id=owner_id AND purpose='vision'),
            (SELECT binding_id FROM model_defaults WHERE purpose='vision'))
            THEN outcome:='cancelled';
        ELSIF r.lease_expires_at<=clock_timestamp() THEN outcome:='unknown';
        ELSIF step IN ('start','send') THEN
            IF step='start' THEN
                UPDATE ai_runs SET state='running',started_at=now(),lease_expires_at=now()+interval '120 seconds'
                    WHERE reader_id=owner_id AND id=r.id;
                UPDATE jobs SET state='running',updated_at=now() WHERE reader_id=owner_id AND id=task;
            ELSE
                UPDATE jobs SET attempts=1,updated_at=now() WHERE reader_id=owner_id AND id=task AND attempts=0;
                IF NOT FOUND THEN RETURN; END IF;
            END IF;
            RETURN QUERY SELECT a.object_key,a.media_type,a.byte_size,a.sha256,b.alias,b.recipient,b.revision;
            RETURN;
        ELSIF step='done' AND j.attempts=1 AND length(trim(transcription))>0 THEN
            SELECT coalesce(max(version_no),0)+1 INTO next_version FROM ocr_versions
                WHERE reader_id=owner_id AND asset_id=a.id;
            INSERT INTO ocr_versions(reader_id,asset_id,version_no,origin,ai_run_id,body)
                VALUES(owner_id,a.id,next_version,'model',r.id,transcription) RETURNING id INTO result;
            INSERT INTO sources(reader_id,ocr_version_id) VALUES(owner_id,result) RETURNING id INTO derived;
            INSERT INTO source_links(reader_id,derived_id,basis_id,relation,position)
                VALUES(owner_id,derived,j.source_id,'basis',0);
            outcome:='done';
        ELSIF step='failed' THEN outcome:='failed';
        ELSE outcome:='unknown';
        END IF;
        UPDATE ai_runs SET state=outcome,finished_at=now(),lease_expires_at=NULL
            WHERE reader_id=owner_id AND id=r.id;
    END $$;
    REVOKE ALL ON FUNCTION vision_batch FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION vision_batch TO afterread_app;
    """)


def downgrade():
    op.execute("""
        DROP FUNCTION vision_batch;
        DROP TRIGGER ocr_terminal ON ai_runs;
        DROP FUNCTION ocr_terminal;
        DROP INDEX active_recognition;
        ALTER TABLE jobs DROP CONSTRAINT jobs_kind_check,
            ADD CONSTRAINT jobs_kind_check CHECK(kind IN ('thumbnail','cleanup'));
        ALTER TABLE sources DROP CONSTRAINT sources_one_target,DROP COLUMN ocr_version_id,
            ADD CONSTRAINT sources_one_target CHECK(num_nonnulls(asset_id,note_version_id,card_version_id,attempt_id,event_id,message_id)=1);
        DROP TABLE ocr_versions;
    """)
