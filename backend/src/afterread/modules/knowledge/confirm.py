def decide_card(mode: str, base: str | None, current: str | None) -> str:
    if mode == "create" and base is None:
        return "new"
    if mode == "revise" and base is not None and base == current:
        return "append"
    return "conflict"


def lock_reader(conn, reader_id):
    # Serialize decisions with removal of their inputs, including pending drafts.
    conn.execute("SELECT pg_advisory_xact_lock(301,hashtext(%s::text))", (reader_id,))


def invalidate_drafts(conn, owner, card=None):
    conn.execute(
        """
        UPDATE drafts d SET payload=NULL, state='invalid', revision=gen_random_uuid()
        WHERE d.reader_id=%s AND state IN ('pending','deferred')
        AND (target_card_id=%s OR EXISTS (
            SELECT FROM reading_runs r WHERE (r.reader_id,r.id)=(d.reader_id,d.run_id)
            AND r.deleted_at IS NOT NULL)
        OR EXISTS (
            SELECT FROM draft_sources ds JOIN sources s
            ON (s.reader_id,s.id)=(ds.reader_id,ds.source_id)
            WHERE (ds.reader_id,ds.draft_id)=(d.reader_id,d.id)
            AND (s.deleted_at IS NOT NULL OR s.invalidated_at IS NOT NULL)))
    """,
        (owner, card),
    )
