"""Small local extraction inside the dispatch transaction. No gateway or retries."""


def extract(turn):
    def shorten(text):
        return text[:160] + ("…" if len(text) > 160 else "")

    return "读者提问：" + shorten(turn[0][3]) + "\nAI 回答：" + shorten(turn[1][3])


def summarize(conn, owner, thread, turn):
    first, last = turn
    row = conn.execute(
        """SELECT body FROM summaries WHERE reader_id=%s AND thread_id=%s
        AND from_seq=%s AND to_seq=%s AND ai_run_id=%s AND invalidated_at IS NULL""",
        (owner, thread, first[0], last[0], first[1]),
    ).fetchone()
    if row:
        return row[0]
    body = extract(turn)
    summary = conn.execute(
        """INSERT INTO summaries(reader_id,thread_id,from_seq,to_seq,ai_run_id,body)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
        (owner, thread, first[0], last[0], first[1], body),
    ).fetchone()[0]
    source = conn.execute(
        "INSERT INTO sources(reader_id,summary_id) VALUES (%s,%s) RETURNING id",
        (owner, summary),
    ).fetchone()[0]
    for position, message in enumerate(turn):
        conn.execute(
            """INSERT INTO source_links(reader_id,derived_id,basis_id,relation,position)
            VALUES (%s,%s,%s,'summary',%s)""",
            (owner, source, message[4], position),
        )
    return body
