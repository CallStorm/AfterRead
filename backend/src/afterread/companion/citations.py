from psycopg.types.json import Jsonb
from afterread.api.drafts import ProfileIdea, NewKnowledge, save_payload


def finish_answer(context, run_id, message, work, texts):
    conn, reader = context
    owner = reader.account_id
    answer = conn.execute(
        """UPDATE messages SET state='complete' WHERE reader_id=%s AND id=%s
        AND state='partial' RETURNING body""",
        (owner, message),
    ).fetchone()[0]
    if not answer or not answer.strip():
        raise ValueError("empty answer")
    source = conn.execute(
        "INSERT INTO sources(reader_id,message_id) VALUES(%s,%s) RETURNING id",
        (owner, message),
    ).fetchone()[0]
    quotes = []
    for pos, (sid, text) in enumerate(texts.items()):
        excerpt = work.citations.get(sid)
        cited = excerpt and excerpt in text and excerpt in answer
        if cited:
            quotes.append(sid)
        conn.execute(
            """INSERT INTO source_links(reader_id,derived_id,basis_id,relation,position,locator)
            VALUES(%s,%s,%s,%s,%s,%s)""",
            (
                owner,
                source,
                sid,
                "citation" if cited else "basis",
                pos,
                Jsonb({"kind": "quote"}) if cited else None,
            ),
        )
    for rank, (title, reason) in enumerate(work.recommendations, 1):
        conn.execute(
            """
            INSERT INTO recommendations(reader_id,ai_run_id,rank,title,reason) VALUES(%s,%s,%s,%s,%s)
        """,
            (owner, run_id, rank, title, reason),
        )
    draft = None
    if work.observation:
        category, statement, scope = work.observation
        content = ProfileIdea(
            kind="profile",
            category=category,
            statement=statement,
            source_ids=[work.question_id, source],
            **({"applicable_scope": scope} if scope else {}),
        )
    elif work.draft:
        title, body = work.draft
        content = NewKnowledge(
            kind="knowledge",
            mode="create",
            title=title,
            source_ids=[source],
            doc={
                "type": "doc",
                "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": body}]}
                ],
            },
        )
    if work.draft or work.observation:
        draft = conn.execute(
            """INSERT INTO drafts(reader_id,kind,run_id,ai_run_id)
            SELECT t.reader_id,%s,t.run_id,r.id FROM threads t JOIN ai_runs r
            ON (t.reader_id,t.id)=(r.reader_id,r.thread_id)
            WHERE r.reader_id=%s AND r.id=%s RETURNING id""",
            (content.kind, owner, run_id),
        ).fetchone()[0]
        save_payload(context, draft, content)
    conn.execute(
        "UPDATE run_inputs SET delivery='responded' WHERE reader_id=%s AND ai_run_id=%s",
        (owner, run_id),
    )
    return quotes, draft
