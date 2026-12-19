"""0204 migration SQL. Keep this definition stable across later upgrades."""

INSTALL_EXPIRY = """
    CREATE FUNCTION expire_uploads() RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
    DECLARE dispatched integer;
    BEGIN
        -- A reservation may have an object even when its final transaction rolled back.
        -- Only retire never-published originals, skipping ongoing uploads.
        WITH stale AS (
            SELECT a.reader_id,a.id
            FROM assets a JOIN accounts r ON r.id=a.reader_id
            WHERE r.status='active' AND a.parent_id IS NULL AND a.state IN ('pending','failed')
              AND a.created_at < now()-interval '24 hours'
              AND NOT EXISTS (SELECT FROM sources s
                  WHERE (s.reader_id,s.asset_id)=(a.reader_id,a.id))
              AND NOT EXISTS (SELECT FROM library_books b
                  WHERE (b.reader_id,b.cover_id)=(a.reader_id,a.id))
            ORDER BY a.created_at,a.id LIMIT 50 FOR UPDATE OF a SKIP LOCKED
        ), removed AS (
            UPDATE assets a SET state='deleted',deleted_at=now() FROM stale t
            WHERE (a.reader_id,a.id)=(t.reader_id,t.id) RETURNING a.reader_id,a.id
        ), tombstones AS (
            INSERT INTO sources(reader_id,asset_id,invalidated_at,deleted_at,auth_epoch)
            SELECT reader_id,id,now(),now(),1 FROM removed RETURNING reader_id,id,auth_epoch
        ), pending AS (
            INSERT INTO jobs(reader_id,kind,source_id,source_epoch,dedup_key)
            SELECT reader_id,'cleanup',id,auth_epoch,'cleanup:' || id || ':' || auth_epoch
            FROM tombstones RETURNING reader_id,id,version
        )
        INSERT INTO oban.oban_jobs(worker,args)
        SELECT 'afterread.jobs.thumbnails.ImageBatch',
            jsonb_build_object('reader_id',reader_id,'job_id',id,'version',version)
        FROM pending;
        GET DIAGNOSTICS dispatched = ROW_COUNT;
        RETURN dispatched;
    END $$;
    REVOKE ALL ON FUNCTION expire_uploads FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION expire_uploads TO afterread_app;
"""
