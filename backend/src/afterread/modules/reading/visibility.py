import unicodedata

from afterread.api.session import SessionError


def compact(value):
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", value or "").casefold() if ch.isalnum()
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


def require_history(conn, owner, card_id):
    # A completed parallel attempt unlocks comparison even if another tab remains open.
    if (
        conn.execute(
            """
        SELECT FROM review_attempts pending
        WHERE reader_id=%s AND card_id=%s AND answered_at IS NULL AND left_at IS NULL
        AND NOT EXISTS (SELECT FROM review_attempts done
            WHERE (done.reader_id,done.card_id)=(pending.reader_id,pending.card_id)
              AND done.answered_at>=pending.started_at)
        LIMIT 1
    """,
            (owner, card_id),
        ).fetchone()
        is not None
    ):
        raise SessionError(409, "ANSWER_REQUIRED")
