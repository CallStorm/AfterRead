import unicodedata

from afterread.api.session import SessionError


def compact(value):
    return "".join(
        ch
        for ch in unicodedata.normalize("NFKC", value or "").casefold()
        if ch.isalnum()
    )


def safe_question(card):
    fallback = "合上书，你还记得当时自己的判断和理由吗？"
    question = card["review_question"]
    plain = compact(question)
    if not plain or not question.strip().endswith(("？", "?")):
        return fallback
    for secret in (
        card["title"],
        card["plain_text"],
        card["change_reason"],
        *(card["topics"] or []),
    ):
        text = compact(secret)
        if not text:
            continue
        width = min(4, len(text))
        if any(plain[i : i + width] in text for i in range(len(plain) - width + 1)):
            return fallback
    return question


# Each independent attempt protects the card until it is answered or explicitly left.
PROTECTED = """
    EXISTS (SELECT FROM review_attempts pending
        WHERE (pending.reader_id,pending.card_id)=(c.reader_id,c.id)
          AND pending.answered_at IS NULL AND pending.left_at IS NULL)
"""


# A later edit can repeat the answer or reuse an image from the original note.
PROTECTED_SOURCES = f"""
    WITH protected_notes AS (
        SELECT DISTINCT n.reader_id,n.note_id
        FROM cards c
        JOIN card_versions v ON (v.reader_id,v.card_id)=(c.reader_id,c.id)
        JOIN sources k ON (k.reader_id,k.card_version_id)=(v.reader_id,v.id)
        JOIN source_links l ON (l.reader_id,l.derived_id)=(k.reader_id,k.id)
        JOIN sources b ON (b.reader_id,b.id)=(l.reader_id,l.basis_id)
        JOIN note_versions n ON (n.reader_id,n.id)=(b.reader_id,b.note_version_id)
        WHERE c.reader_id=%s AND c.deleted_at IS NULL AND {PROTECTED}
    ), versions AS (
        SELECT s.reader_id,s.id FROM protected_notes p
        JOIN note_versions n USING (reader_id,note_id)
        JOIN sources s ON (s.reader_id,s.note_version_id)=(n.reader_id,n.id)
    )
    SELECT id FROM versions
    UNION SELECT l.basis_id FROM versions v JOIN source_links l
        ON (l.reader_id,l.derived_id)=(v.reader_id,v.id)
"""


def require_history(conn, owner, card_id):
    blocked = conn.execute(
        "SELECT 1 FROM cards c WHERE c.reader_id=%s AND c.id=%s AND c.deleted_at IS NULL AND "
        + PROTECTED,
        (owner, card_id),
    ).fetchone()
    if blocked:
        raise SessionError(409, "ANSWER_REQUIRED")


def reviewing(conn, owner):
    return bool(
        conn.execute(
            """SELECT 1 FROM review_attempts WHERE reader_id=%s
        AND answered_at IS NULL AND left_at IS NULL LIMIT 1""",
            (owner,),
        ).fetchone()
    )


def require_discussion(conn, owner):
    if reviewing(conn, owner):
        raise SessionError(409, "ANSWER_REQUIRED")
