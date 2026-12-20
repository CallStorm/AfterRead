from afterread.modules.knowledge.confirm import invalidate_drafts
from afterread.jobs.dispatch import schedule


def revoke_notes(conn, reader_id, *, book_id=None, note_id=None):
    """Detach deleted roots from retrieval and invalidate downstream material."""
    if (book_id is None) == (note_id is None):
        raise ValueError("expected one removal scope")
    scope = "n.id=%s" if note_id else "r.library_book_id=%s"
    attachments = conn.execute(
        f"""
        WITH RECURSIVE removed AS (
            UPDATE notes n SET deleted_at=now() FROM reading_runs r
            WHERE (r.reader_id,r.id)=(n.reader_id,n.run_id)
                AND n.reader_id=%s AND n.deleted_at IS NULL AND {scope}
            RETURNING n.reader_id,n.id
        ), roots AS (
            SELECT s.reader_id,s.id FROM removed n JOIN note_versions v
                ON (v.reader_id,v.note_id)=(n.reader_id,n.id)
            JOIN sources s ON (s.reader_id,s.note_version_id)=(v.reader_id,v.id)
        ), affected AS (
            SELECT * FROM roots UNION
            SELECT l.reader_id,l.derived_id FROM affected a JOIN source_links l
                ON (l.reader_id,l.basis_id)=(a.reader_id,a.id)
            WHERE NOT EXISTS (
                SELECT FROM sources child
                WHERE (child.reader_id,child.id)=(l.reader_id,l.derived_id)
                AND child.card_version_id IS NOT NULL AND l.relation IN ('basis','related'))
        )
        , revoked AS (UPDATE sources s SET invalidated_at=now(),auth_epoch=auth_epoch+1,
            searchable=false,cross_book=false,
            deleted_at=CASE WHEN s.id IN (SELECT id FROM roots) THEN now() ELSE deleted_at END
        FROM affected a WHERE (s.reader_id,s.id)=(a.reader_id,a.id)
        RETURNING s.reader_id,s.id)
        SELECT a.id,b.id FROM assets a JOIN sources b
            ON (b.reader_id,b.asset_id)=(a.reader_id,a.id)
        WHERE a.state='ready' AND EXISTS (
            SELECT FROM source_links l JOIN revoked r
                ON (l.reader_id,l.derived_id)=(r.reader_id,r.id)
            WHERE (l.reader_id,l.basis_id)=(b.reader_id,b.id) AND l.relation='attachment'
        )
        ORDER BY a.id FOR UPDATE OF a
    """,
        (reader_id, note_id or book_id),
    ).fetchall()
    # Recheck after acquiring the original's lock, with a fresh READ COMMITTED snapshot.
    for asset_id, source_id in attachments:
        if not has_references(conn, reader_id, asset_id, source_id):
            revoke_asset(conn, reader_id, asset_id)
            schedule(conn, reader_id, source_id, "cleanup")
    invalidate_drafts(conn, reader_id)


def has_references(conn, reader_id, asset_id, source_id) -> bool:
    return conn.execute(
        """
        SELECT EXISTS (
            SELECT FROM source_links l JOIN sources d
                ON (d.reader_id,d.id)=(l.reader_id,l.derived_id)
            WHERE l.reader_id=%s AND l.basis_id=%s
                AND d.ocr_version_id IS NULL AND d.deleted_at IS NULL AND d.invalidated_at IS NULL)
        OR EXISTS (SELECT FROM library_books WHERE reader_id=%s AND cover_id=%s AND deleted_at IS NULL)
    """,
        (reader_id, source_id, reader_id, asset_id),
    ).fetchone()[0]


def revoke_asset(conn, reader_id, asset_id):
    conn.execute("""UPDATE ai_runs r SET state='cancelled',finished_at=now(),lease_expires_at=NULL
        FROM jobs j JOIN sources s ON (j.reader_id,j.source_id)=(s.reader_id,s.id)
        WHERE (r.reader_id,r.id)=(j.reader_id,j.ai_run_id) AND s.reader_id=%s AND s.asset_id=%s
        AND j.kind='recognition' AND r.state IN ('pending','running')""",(reader_id,asset_id))
    conn.execute("""UPDATE content_grants g SET revoked_at=now() FROM sources s
        WHERE (g.reader_id,g.source_id)=(s.reader_id,s.id) AND s.reader_id=%s AND s.asset_id=%s
        AND g.revoked_at IS NULL""",(reader_id,asset_id))
    conn.execute("""WITH removed AS (UPDATE ocr_versions SET body=NULL,purged_at=now()
        WHERE reader_id=%s AND asset_id=%s RETURNING reader_id,id)
        UPDATE sources s SET deleted_at=now(),invalidated_at=now(),auth_epoch=auth_epoch+1
        FROM removed o WHERE (s.reader_id,s.ocr_version_id)=(o.reader_id,o.id)""",(reader_id,asset_id))
    conn.execute(
        """
        UPDATE assets SET state='deleted',deleted_at=now()
        WHERE reader_id=%s AND (id=%s OR parent_id=%s)
    """,
        (reader_id, asset_id, asset_id),
    )
    conn.execute(
        """
        UPDATE sources SET deleted_at=now(),invalidated_at=now(),auth_epoch=auth_epoch+1,
            searchable=false,cross_book=false
        WHERE reader_id=%s AND asset_id=%s
    """,
        (reader_id, asset_id),
    )
    conn.execute(
        """
        UPDATE jobs SET state='cancelled',version=version+1,updated_at=now(),error_code=NULL
        WHERE reader_id=%s AND source_id=(SELECT id FROM sources WHERE reader_id=%s AND asset_id=%s)
            AND kind='thumbnail' AND state IN ('queued','running','paused','failed')
        """,
        (reader_id, reader_id, asset_id),
    )
    invalidate_drafts(conn, reader_id)
