"""Validate explicit material. Never infer permission from a link or a previous turn."""

from afterread.modules.profile.preferences import personalize
from afterread.api.library import get_reading, one
from afterread.api.models import local_choice, verify
from afterread.api.session import SessionError
from afterread.api.sources import get_source
from afterread.modules.knowledge.confirm import lock_reader
from afterread.modules.reading.visibility import require_history, require_discussion
from afterread.modules.conversations.scope import selected_sources


def check_scope(context, thread, run, chosen, excluded):
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    if (
        thread["closed_at"]
        or local_choice(conn, "chat").binding_id != run["binding_id"]
    ):
        raise SessionError(409, "MODEL_BINDING_CONFLICT")
    require_discussion(conn, owner)
    reading = thread["reading_id"]
    if run["scenario"] == "compare":
        if (
            not reading
            or not conn.execute(
                """
            SELECT 1 FROM notes n JOIN note_versions v ON (n.reader_id,n.id)=(v.reader_id,v.note_id)
            JOIN sources s ON (s.reader_id,s.note_version_id)=(v.reader_id,v.id)
            WHERE n.reader_id=%s AND n.run_id=%s AND n.kind='initial' AND v.id=%s
            AND n.deleted_at IS NULL AND v.purged_at IS NULL AND s.invalidated_at IS NULL AND s.deleted_at IS NULL
        """,
                (owner, reading, run["initial_note_version_id"]),
            ).fetchone()
        ):
            raise SessionError(409, "ANSWER_REQUIRED")
    if run["scenario"] == "review_feedback":
        answer = conn.execute(
            """
            SELECT a.card_id,v.run_id FROM review_attempts a JOIN card_versions v
            ON (v.reader_id,v.id)=(a.reader_id,a.card_version_id)
            WHERE a.reader_id=%s AND a.id=%s AND a.answered_at IS NOT NULL AND v.purged_at IS NULL
        """,
            (owner, run["attempt_id"]),
        ).fetchone()
        if not answer or (reading and answer[1] != reading):
            raise SessionError(409, "ANSWER_REQUIRED")
        require_history(conn, owner, answer[0])
    if (
        run.get("prompt_id")
        and not conn.execute(
            """
        SELECT 1 FROM prompt_versions WHERE reader_id=%s AND id=%s AND scenario=%s AND deleted_at IS NULL
    """,
            (owner, run["prompt_id"], run["scenario"]),
        ).fetchone()
    ):
        raise SessionError(404, "RESOURCE_UNAVAILABLE")

    if chosen & excluded:
        raise SessionError(422, "INVALID_INPUT")
    for source in excluded:
        one(
            conn, "SELECT id FROM sources WHERE reader_id=%s AND id=%s", (owner, source)
        )
    # Include every dependency in checks, never automatically in the payload.
    rows = conn.execute(
        """
        WITH RECURSIVE basis(id) AS (
            SELECT unnest(%s::uuid[]) UNION
            SELECT l.basis_id FROM basis b JOIN source_links l ON l.derived_id=b.id WHERE l.reader_id=%s
        ) SELECT id FROM basis
    """,
        (list(chosen), owner),
    ).fetchall()
    allowed = set()
    for (source,) in rows:
        if source in excluded:
            raise SessionError(422, "INVALID_INPUT")
        item = get_source(source, context)
        # An explicit historic version may be examined, but an older answer
        # must not silently reintroduce a superseded dependency.
        if source not in chosen and item["kind"] in ("note_version", "card_version"):
            table, parent = (
                ("note_versions", "note_id")
                if item["kind"] == "note_version"
                else ("card_versions", "card_id")
            )
            if conn.execute(
                f"""SELECT 1 FROM {table} v JOIN {table} newer
                ON (newer.reader_id,newer.{parent})=(v.reader_id,v.{parent})
                WHERE v.reader_id=%s AND v.id=%s AND newer.version_no>v.version_no""",
                (owner, item["entity_id"]),
            ).fetchone():
                raise SessionError(409, "SCOPE_CONFLICT")
        if source in chosen and not item["text"]:
            raise SessionError(422, "INVALID_INPUT")
        if item["kind"] == "profile_version":
            current = conn.execute(
                """
                SELECT NOT i.disabled FROM profile_items i JOIN profile_versions v
                ON (i.reader_id,i.id)=(v.reader_id,v.item_id)
                WHERE i.reader_id=%s AND v.id=%s AND i.deleted_at IS NULL
                AND NOT EXISTS(SELECT FROM profile_versions n WHERE
                (n.reader_id,n.item_id)=(v.reader_id,v.item_id) AND n.version_no>v.version_no)
            """,
                (owner, item["entity_id"]),
            ).fetchone()
            if not personalize(
                bool(current),
                bool(current and current[0]),
                bool(item["text"]),
                source not in excluded,
            ):
                raise SessionError(409, "SCOPE_CONFLICT")
        prior = item["reading_id"]
        if prior and reading and prior != reading:
            current = get_reading(reading, context)
            origin = get_reading(prior, context)
            if (
                run["scenario"] != "compare"
                or current["book_id"] != origin["book_id"]
                or origin["run_no"] >= current["run_no"]
            ):
                raise SessionError(409, "SCOPE_CONFLICT")
        if not reading and prior and not item["cross_book"]:
            raise SessionError(409, "SCOPE_CONFLICT")
        if (
            item["kind"] == "note_version"
            and conn.execute(
                """
            SELECT 1 FROM note_versions v JOIN notes n ON (v.reader_id,v.note_id)=(n.reader_id,n.id)
            JOIN reading_sessions at_note ON (n.reader_id,n.session_id)=(at_note.reader_id,at_note.id)
            WHERE v.reader_id=%s AND v.id=%s AND at_note.progress_pct>(
                SELECT progress_pct FROM reading_sessions WHERE reader_id=n.reader_id AND run_id=n.run_id
                AND progress_pct IS NOT NULL ORDER BY occurred_at DESC,id DESC LIMIT 1)
        """,
                (owner, item["entity_id"]),
            ).fetchone()
        ):
            raise SessionError(409, "SCOPE_CONFLICT")
        allowed.add(source)
    try:
        return selected_sources(chosen, excluded, allowed)
    except ValueError:
        raise SessionError(422, "INVALID_INPUT") from None


def checked_inputs(context, run_id, *, before_send=False):
    """Call inside the reader transaction before dispatch and again before writing back."""
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    run = one(
        conn,
        """SELECT r.*, t.run_id AS reading_id,t.closed_at FROM ai_runs r
        JOIN threads t ON (r.reader_id,r.thread_id)=(t.reader_id,t.id)
        WHERE r.reader_id=%s AND r.id=%s""",
        (owner, run_id),
    )
    if run["state"] not in ("pending", "running"):
        raise SessionError(403, "GRANT_REVOKED")
    if (
        run["state"] == "running"
        and not conn.execute(
            "SELECT 1 FROM ai_runs WHERE reader_id=%s AND id=%s AND lease_expires_at>clock_timestamp()",
            (owner, run_id),
        ).fetchone()
    ):
        raise SessionError(409, "RUN_EXPIRED")
    choices = conn.execute(
        "SELECT source_id,choice FROM run_source_choices WHERE reader_id=%s AND ai_run_id=%s",
        (owner, run_id),
    ).fetchall()
    selected = {s for s, k in choices if k == "selected"}
    excluded = {s for s, k in choices if k == "excluded"}
    entries = conn.execute(
        """
        SELECT i.source_id, g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at>clock_timestamp())
          AND g.binding_id=%s AND (g.only_run_id IS NULL OR g.only_run_id=i.ai_run_id)
          AND i.delivery IN ('pending','responded')
          AND (i.step_no=1 OR (g.only_run_id IS NULL AND s.searchable)),
          m.ai_run_id=i.ai_run_id AND m.speaker='reader',
          CASE WHEN g.only_run_id IS NULL AND i.step_no=1 THEN 0 ELSE i.step_no END
        FROM run_inputs i JOIN content_grants g ON (i.reader_id,i.source_id,i.grant_id)=(g.reader_id,g.source_id,g.id)
        JOIN sources s ON (s.reader_id,s.id)=(i.reader_id,i.source_id)
        LEFT JOIN messages m ON (s.reader_id,s.message_id)=(m.reader_id,m.id)
        WHERE i.reader_id=%s AND i.ai_run_id=%s
    """,
        (run["binding_id"], owner, run_id),
    ).fetchall()
    if (
        not any(question for _, _, question, _ in entries)
        or not all(ok for _, ok, _, _ in entries)
        or {s for s, _, question, step in entries if not question and step == 1}
        != selected
    ):
        raise SessionError(403, "GRANT_REVOKED")
    check_scope(
        context,
        run,
        run,
        selected | {s for s, _, _, step in entries if step != 1},
        excluded,
    )
    result = {s: get_source(s, context)["text"] for s, _, _, _ in entries}
    if before_send or run["state"] == "running":
        verify(local_choice(conn, "chat"))
    return result
