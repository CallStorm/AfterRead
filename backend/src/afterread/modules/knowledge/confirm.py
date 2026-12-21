from afterread.modules.practice.history import append_event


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


def write_plan(conn, owner, content, links):
    (practice,) = conn.execute(
        "INSERT INTO practices(reader_id,next_followup_at) VALUES (%s,%s) RETURNING id",
        (owner, content.next_followup_at),
    ).fetchone()
    return append_event(
        conn,
        owner,
        practice,
        1,
        "plan",
        None,
        content.plan,
        content.next_followup_at,
        links,
        content.expected_result,
    )


def write_profile(conn, owner, content, links):
    from psycopg.types.json import Jsonb
    from afterread.api.session import SessionError

    if content.base_profile_version_id:
        old = conn.execute(
            """
            SELECT v.item_id,v.version_no FROM profile_versions v
            JOIN profile_items i ON (i.reader_id,i.id)=(v.reader_id,v.item_id)
            WHERE v.reader_id=%s AND v.id=%s AND i.deleted_at IS NULL AND NOT EXISTS(
              SELECT FROM profile_versions n WHERE (n.reader_id,n.item_id)=(v.reader_id,v.item_id)
                AND n.version_no>v.version_no)
        """,
            (owner, content.base_profile_version_id),
        ).fetchone()
        if not old:
            raise SessionError(409, "REVISION_CONFLICT")
        item, number = old
    else:
        item = conn.execute(
            "INSERT INTO profile_items(reader_id) VALUES(%s) RETURNING id", (owner,)
        ).fetchone()[0]
        number = 0
    version = conn.execute(
        """
        INSERT INTO profile_versions(reader_id,item_id,version_no,content) VALUES(%s,%s,%s,%s) RETURNING id
    """,
        (
            owner,
            item,
            number + 1,
            Jsonb(content.model_dump(mode="json", exclude_none=True)),
        ),
    ).fetchone()[0]
    source = conn.execute(
        "INSERT INTO sources(reader_id,profile_version_id) VALUES(%s,%s) RETURNING id",
        (owner, version),
    ).fetchone()[0]
    for pos, (sid, relation) in enumerate(links):
        conn.execute(
            "INSERT INTO source_links(reader_id,derived_id,basis_id,relation,position) VALUES(%s,%s,%s,%s,%s)",
            (owner, source, sid, relation, pos),
        )
    return source
