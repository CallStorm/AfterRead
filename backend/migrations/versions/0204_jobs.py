"""Reader-visible image jobs. Oban is transient, business state is durable."""

from alembic import op

from afterread.jobs.expiry import INSTALL_EXPIRY

revision = "0204"
down_revision = "0203"


def upgrade():
    op.execute("""
        CREATE TABLE jobs (
            reader_id uuid NOT NULL REFERENCES accounts(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            kind text NOT NULL CHECK (kind IN ('thumbnail','cleanup')),
            dedup_key text NOT NULL,
            source_id uuid NOT NULL,
            source_epoch bigint NOT NULL,
            version bigint NOT NULL DEFAULT 1,
            state text NOT NULL DEFAULT 'queued' CHECK (state IN
                ('queued','running','paused','cancelled','done','failed','unknown')),
            attempts int NOT NULL DEFAULT 0,
            done_count bigint NOT NULL DEFAULT 0 CHECK (done_count BETWEEN 0 AND 1),
            total_count bigint NOT NULL DEFAULT 1 CHECK (total_count=1),
            error_code text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(reader_id,id),
            UNIQUE(reader_id,dedup_key),
            FOREIGN KEY(reader_id,source_id) REFERENCES sources(reader_id,id)
        );
        CREATE INDEX jobs_state ON jobs(reader_id,state,updated_at);
        CREATE INDEX jobs_page ON jobs(reader_id,created_at,id);
        ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_rows ON jobs TO afterread_app
            USING (reader_id=(SELECT current_reader()))
            WITH CHECK (reader_id=(SELECT current_reader()));
        GRANT SELECT, INSERT, UPDATE(state,version,error_code,updated_at)
            ON jobs TO afterread_app;

        -- No user session is passed to Oban. Limit the worker to one executing
        -- delivery and its immutable source. Lock in the same order as deletion.
        CREATE FUNCTION image_batch(owner_id uuid, task uuid, revision bigint,
            delivery bigint, step text, bytes_written bigint, checksum text)
        RETURNS TABLE(kind text, object_key text, media_type text, byte_size bigint, sha256 text)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
        DECLARE
            j jobs;
            s sources;
            a assets;
            linked boolean;
        BEGIN
            IF NOT EXISTS (SELECT FROM oban.oban_jobs q WHERE q.id=delivery
                AND q.worker='afterread.jobs.thumbnails.ImageBatch' AND q.state='executing' AND q.args=jsonb_build_object(
                    'reader_id',owner_id,'job_id',task,'version',revision)) THEN RETURN; END IF;
            -- Serialize publication against account suspension.
            PERFORM FROM accounts WHERE id=owner_id AND status='active' FOR SHARE;
            IF NOT FOUND THEN
                UPDATE jobs SET state='cancelled',updated_at=now()
                WHERE reader_id=owner_id AND id=task AND version=revision
                    AND state IN ('queued','running');
                RETURN;
            END IF;
            SELECT x.* INTO a FROM assets x JOIN sources b
                ON (x.reader_id,x.id)=(b.reader_id,b.asset_id)
                JOIN jobs t ON (b.reader_id,b.id)=(t.reader_id,t.source_id)
                WHERE t.reader_id=owner_id AND t.id=task AND t.version=revision
                    AND t.state IN ('queued','running') AND x.parent_id IS NULL
                FOR UPDATE OF x;
            IF NOT FOUND THEN RETURN; END IF;
            SELECT * INTO s FROM sources WHERE reader_id=owner_id AND asset_id=a.id FOR UPDATE;
            SELECT * INTO j FROM jobs WHERE reader_id=owner_id AND id=task
                AND version=revision AND source_id=s.id AND state IN ('queued','running')
                FOR UPDATE;
            IF NOT FOUND THEN RETURN; END IF;
            linked := EXISTS (SELECT FROM source_links l JOIN sources d
                ON (l.reader_id,l.derived_id)=(d.reader_id,d.id)
                WHERE l.reader_id=owner_id AND l.basis_id=s.id AND d.deleted_at IS NULL
                AND d.invalidated_at IS NULL)
                OR EXISTS (SELECT FROM library_books WHERE reader_id=owner_id
                    AND cover_id=a.id AND deleted_at IS NULL);
            IF s.auth_epoch<>j.source_epoch OR
                (j.kind='thumbnail' AND (a.state<>'ready' OR s.deleted_at IS NOT NULL
                    OR s.invalidated_at IS NOT NULL OR NOT linked)) OR
                (j.kind='cleanup' AND (a.state<>'deleted' OR s.deleted_at IS NULL OR linked)) THEN
                UPDATE jobs SET state='cancelled',updated_at=now() WHERE reader_id=owner_id AND id=task;
                RETURN;
            END IF;
            IF step='start' THEN
                UPDATE jobs SET state='running',updated_at=now() WHERE reader_id=owner_id AND id=task;
            ELSIF j.state<>'running' THEN RETURN;
            ELSIF step='failed' THEN
                UPDATE jobs SET state='failed',error_code='IMAGE_PROCESSING_FAILED',
                    attempts=attempts+1,updated_at=now() WHERE reader_id=owner_id AND id=task;
            ELSIF step='done' THEN
                IF j.kind='thumbnail' THEN
                    INSERT INTO assets(reader_id,parent_id,kind,object_key,media_type,byte_size,sha256,state)
                    VALUES(owner_id,a.id,'thumbnail',a.object_key||'.thumb','image/webp',
                        bytes_written,checksum,'ready')
                    ON CONFLICT (reader_id,parent_id) DO NOTHING;
                END IF;
                UPDATE jobs SET state='done',done_count=1,updated_at=now()
                    WHERE reader_id=owner_id AND id=task;
            END IF;
            RETURN QUERY SELECT j.kind,a.object_key,a.media_type,a.byte_size,a.sha256;
        END $$;
        REVOKE ALL ON FUNCTION image_batch FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION image_batch TO afterread_app;
    """)

    # 0203 revoked note attachments without removing their S3 objects.
    # Their tombstones cannot distinguish prior successful physical removal.
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT 1 FROM sources WHERE asset_id IS NOT NULL AND deleted_at IS NOT NULL LIMIT 1"
        )
        .first()
    ):
        from oban.schema import install_sql

        op.get_bind().exec_driver_sql(install_sql("oban").replace("%", "%%"))
        op.execute("""
            WITH pending AS (
                INSERT INTO jobs(reader_id,kind,source_id,source_epoch,dedup_key)
                SELECT s.reader_id,'cleanup',s.id,s.auth_epoch,'cleanup:' || s.id || ':' || s.auth_epoch
                FROM sources s JOIN assets a ON (a.reader_id,a.id)=(s.reader_id,s.asset_id)
                WHERE s.deleted_at IS NOT NULL AND a.state='deleted'
                RETURNING reader_id,id,version
            )
            INSERT INTO oban.oban_jobs(worker,args)
            SELECT 'afterread.jobs.thumbnails.ImageBatch',
                jsonb_build_object('reader_id',reader_id,'job_id',id,'version',version)
            FROM pending
        """)

    op.execute(INSTALL_EXPIRY)


def downgrade():
    op.execute("DROP FUNCTION expire_uploads")
    op.execute("DROP FUNCTION image_batch; DROP TABLE jobs")
