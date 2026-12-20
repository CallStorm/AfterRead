def tried_count(events: list[tuple[str, str]]) -> int:
    return len({p for p, kind in events if kind in {"attempt", "result"}})


def append_event(
    conn, owner, practice, seq, kind, occurred, text, due, links, expected=None
):
    (event,) = conn.execute(
        """INSERT INTO practice_events(reader_id,practice_id,seq,kind,occurred_at,text,
        next_followup_at,expected_result)
        VALUES (%s,%s,%s,%s,coalesce(%s,clock_timestamp()),%s,%s,%s) RETURNING id""",
        (owner, practice, seq, kind, occurred, text, due, expected),
    ).fetchone()
    (source,) = conn.execute(
        "INSERT INTO sources(reader_id,event_id) VALUES (%s,%s) RETURNING id",
        (owner, event),
    ).fetchone()
    for pos, (basis, relation) in enumerate(links):
        conn.execute(
            """INSERT INTO source_links(reader_id,derived_id,basis_id,relation,position)
            VALUES (%s,%s,%s,%s,%s)""",
            (owner, source, basis, relation, pos),
        )
    return source
