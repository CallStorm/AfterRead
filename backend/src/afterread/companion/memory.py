from afterread.api.sources import get_source
from afterread.api.library import one
from afterread.api.session import SessionError
from afterread.companion.context import check_scope
from afterread.jobs.summaries import summarize


def usable_summary(
    last_seq: int, start: int, end: int, recent_start: int, all_sources_allowed: bool
) -> bool:
    return all_sources_allowed and 0 <= last_seq < start <= end < recent_start


def recall(context, run_id, explicit):
    """Select only complete pairs with two current grants. No remote work here."""
    conn, reader = context
    owner = reader.account_id
    args = owner, run_id
    run = one(
        conn,
        """SELECT r.*,t.run_id AS reading_id,t.closed_at,q.seq,q.body AS question
        FROM ai_runs r JOIN threads t ON (t.reader_id,t.id)=(r.reader_id,r.thread_id)
        JOIN messages q ON (q.reader_id,q.ai_run_id)=(r.reader_id,r.id) AND q.speaker='reader'
        WHERE r.reader_id=%s AND r.id=%s""",
        args,
    )
    remaining = 8000 - sum(len(text) for text in explicit.values())
    if remaining <= 0 or run["scenario"] != "discuss":
        return [], set(), False
    excluded = {
        r[0]
        for r in conn.execute(
            """SELECT source_id FROM run_source_choices
        WHERE reader_id=%s AND ai_run_id=%s AND choice='excluded'""",
            args,
        )
    }
    rows = conn.execute(
        """SELECT m.seq,m.ai_run_id,m.speaker,m.body,s.id,g.id
        FROM messages m JOIN sources s ON (m.reader_id,m.id)=(s.reader_id,s.message_id)
        JOIN LATERAL (SELECT id FROM content_grants WHERE reader_id=s.reader_id AND source_id=s.id
          AND binding_id=%s AND only_run_id IS NULL AND revoked_at IS NULL
          AND (expires_at IS NULL OR expires_at>clock_timestamp()) ORDER BY granted_at DESC LIMIT 1) g ON true
        WHERE m.reader_id=%s AND m.thread_id=%s AND m.seq<%s AND m.state='complete'
          AND m.purged_at IS NULL AND s.deleted_at IS NULL AND s.invalidated_at IS NULL
        ORDER BY m.seq DESC LIMIT 32""",
        (run["binding_id"], owner, run["thread_id"], run["seq"]),
    ).fetchall()
    verbatim = any(
        term in run["question"] for term in ("原话", "原文", "逐字", "当时怎么说")
    )
    recent_start = 1 if verbatim else max(1, run["seq"] - 4)
    history = []
    compressed = set()
    for last, first in zip(rows, rows[1:]):
        if not (
            first[2] == "reader"
            and last[2] == "assistant"
            and first[0] + 1 == last[0]
            and first[1] == last[1]
        ):
            continue
        ids = {first[4], last[4]}
        if ids.intersection(explicit):
            continue
        try:
            check_scope(context, run, run, ids, excluded)
        except SessionError:
            continue
        old = usable_summary(0, first[0], last[0], recent_start, True)
        turn = (first, last)
        cost = sum(len(row[3]) for row in turn)
        if old:
            if remaining < 340:
                continue
            body = summarize(conn, owner, run["thread_id"], turn)
            cost = len(body)
        if cost > remaining:
            continue
        remaining -= cost
        item = {"reader": str(first[4]), "assistant": str(last[4]), "seq": first[0]}
        if old:
            item["summary"] = body
            compressed.update(ids)
        history.append(item)
        for row in turn:
            conn.execute(
                """INSERT INTO run_inputs(reader_id,ai_run_id,source_id,grant_id,step_no,delivery)
                VALUES (%s,%s,%s,%s,1,'pending')""",
                (*args, row[4], row[5]),
            )
    # Goals are never inferred from the conversation. Only confirmed current
    # versions with an independent persistent chat grant can be picked.
    added = False
    if remaining > 0:
        goals = conn.execute(
            """SELECT s.id,g.id FROM profile_versions p
            JOIN sources s ON (s.reader_id,s.profile_version_id)=(p.reader_id,p.id)
            JOIN profile_items i ON (i.reader_id,i.id)=(p.reader_id,p.item_id)
            JOIN LATERAL (SELECT id FROM content_grants WHERE reader_id=s.reader_id AND source_id=s.id
                AND binding_id=%s AND only_run_id IS NULL AND revoked_at IS NULL
                AND (expires_at IS NULL OR expires_at>clock_timestamp()) ORDER BY granted_at DESC LIMIT 1) g ON true
            WHERE p.reader_id=%s AND p.content->>'category'='goal' AND NOT i.disabled AND i.deleted_at IS NULL
              AND NOT EXISTS(SELECT FROM profile_versions v WHERE (v.reader_id,v.item_id)=(p.reader_id,p.item_id)
                  AND v.version_no>p.version_no)
            ORDER BY p.created_at DESC LIMIT 3""",
            (run["binding_id"], owner),
        )
        for source, grant in goals:
            if source in explicit or source in excluded:
                continue
            try:
                check_scope(context, run, run, {source}, excluded)
                size = len(get_source(source, context)["text"])
            except SessionError:
                continue
            if size > remaining:
                continue
            conn.execute(
                """INSERT INTO run_inputs(reader_id,ai_run_id,source_id,grant_id,step_no,delivery)
                VALUES (%s,%s,%s,%s,1,'pending')""",
                (*args, source, grant),
            )
            remaining -= size
            added = True
    return history[::-1], compressed, added
