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


# A completed parallel attempt unlocks comparison even if another tab remains open.
PROTECTED = """
    EXISTS (SELECT FROM review_attempts pending
        WHERE (pending.reader_id,pending.card_id)=(c.reader_id,c.id)
          AND pending.answered_at IS NULL AND pending.left_at IS NULL
          AND NOT EXISTS (SELECT FROM review_attempts done
            WHERE (done.reader_id,done.card_id)=(pending.reader_id,pending.card_id)
              AND done.answered_at>=pending.started_at))
"""


def require_history(conn, owner, card_id):
    blocked = conn.execute(
        "SELECT 1 FROM cards c WHERE c.reader_id=%s AND c.id=%s AND c.deleted_at IS NULL AND "
        + PROTECTED,
        (owner, card_id),
    ).fetchone()
    if blocked:
        raise SessionError(409, "ANSWER_REQUIRED")
