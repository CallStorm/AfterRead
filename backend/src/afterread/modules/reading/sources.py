def revoke_notes(conn, reader_id, *, book_id=None, note_id=None):
    """Detach deleted roots from retrieval and invalidate downstream material."""
    if (book_id is None) == (note_id is None):
        raise ValueError("expected one removal scope")
    scope = "n.id=%s" if note_id else "r.library_book_id=%s"
    conn.execute(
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
        )
        UPDATE sources s SET invalidated_at=now(),auth_epoch=auth_epoch+1,
            searchable=false,cross_book=false,
            deleted_at=CASE WHEN s.id IN (SELECT id FROM roots) THEN now() ELSE deleted_at END
        FROM affected a WHERE (s.reader_id,s.id)=(a.reader_id,a.id)
    """,
        (reader_id, note_id or book_id),
    )
