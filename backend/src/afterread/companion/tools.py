import re
from dataclasses import dataclass, field
from typing import Callable
from time import monotonic
from afterread.telemetry.details import elapsed
from uuid import UUID

from afterread.api.library import one
from afterread.api.session import SessionError
from afterread.companion.context import check_scope


def origins(context, ids):
    """Keep provenance separate from the verbatim text used for citations."""
    conn, reader = context
    if not ids:
        return {}
    rows = conn.execute(
        """SELECT s.id,b.title,(s.created_at AT TIME ZONE a.timezone)::date,
        coalesce(m.speaker,'reader') FROM sources s
        JOIN accounts a ON a.id=s.reader_id
        LEFT JOIN note_versions v ON (v.reader_id,v.id)=(s.reader_id,s.note_version_id)
        LEFT JOIN notes n ON (n.reader_id,n.id)=(s.reader_id,v.note_id)
        LEFT JOIN messages m ON (m.reader_id,m.id)=(s.reader_id,s.message_id)
        LEFT JOIN threads t ON (t.reader_id,t.id)=(s.reader_id,m.thread_id)
        LEFT JOIN card_versions k ON (k.reader_id,k.id)=(s.reader_id,s.card_version_id)
        JOIN reading_runs r ON r.reader_id=s.reader_id AND r.id=coalesce(n.run_id,t.run_id,k.run_id)
        JOIN library_books b ON (b.reader_id,b.id)=(r.reader_id,r.library_book_id)
        WHERE s.reader_id=%s AND s.id=ANY(%s) AND b.deleted_at IS NULL AND s.cross_book""",
        (reader.account_id, list(ids)),
    ).fetchall()
    return {
        str(s): dict(book=title, date=str(day), speaker=speaker)
        for s, title, day, speaker in rows
    }


def lookup(context, run_id, query, step):
    conn, reader = context
    args = reader.account_id, run_id
    run = one(
        conn,
        """SELECT r.*,t.run_id AS reading_id,t.closed_at FROM ai_runs r JOIN threads t
        ON (t.reader_id,t.id)=(r.reader_id,r.thread_id) WHERE r.reader_id=%s AND r.id=%s""",
        args,
    )
    excluded = {
        r[0]
        for r in conn.execute(
            "SELECT source_id FROM run_source_choices WHERE reader_id=%s AND ai_run_id=%s AND choice='excluded'",
            args,
        )
    }
    rows = conn.execute(
        """
        SELECT DISTINCT ON (s.id) s.id,g.id,coalesce(v.plain_text,m.body,k.plain_text) FROM content_grants g
        JOIN sources s ON (s.reader_id,s.id)=(g.reader_id,g.source_id)
        LEFT JOIN note_versions v ON (s.reader_id,s.note_version_id)=(v.reader_id,v.id)
        LEFT JOIN messages m ON (s.reader_id,s.message_id)=(m.reader_id,m.id) AND m.state='complete'
        LEFT JOIN card_versions k ON (s.reader_id,s.card_version_id)=(k.reader_id,k.id)
        WHERE g.reader_id=%s AND g.binding_id=%s AND g.only_run_id IS NULL AND g.revoked_at IS NULL
          AND (g.expires_at IS NULL OR g.expires_at>clock_timestamp()) AND s.searchable
          AND s.invalidated_at IS NULL AND s.deleted_at IS NULL
          AND strpos(lower(coalesce(v.plain_text,m.body,k.plain_text)),lower(%s))>0
          AND NOT EXISTS(SELECT FROM run_inputs i WHERE (i.reader_id,i.source_id)=(s.reader_id,s.id) AND i.ai_run_id=%s)
        ORDER BY s.id,g.granted_at DESC LIMIT 12
    """,
        (reader.account_id, run["binding_id"], query, run_id),
    ).fetchall()
    result = {}
    remaining = 3000
    for source, grant, text in rows:
        if len(text) > remaining:
            continue
        try:
            check_scope(context, run, run, {source}, excluded)
        except SessionError:
            continue
        conn.execute(
            """INSERT INTO run_inputs(reader_id,ai_run_id,source_id,grant_id,step_no,delivery)
            VALUES (%s,%s,%s,%s,%s,'pending')""",
            (*args, source, grant, step),
        )
        remaining -= len(text)
        result[source] = text
        if len(result) == 3:
            break
    return result, len(rows), origins(context, result) if not run["reading_id"] else {}


@dataclass
class Work:
    alias: str
    scenario: str
    question_id: UUID
    texts: dict[UUID, str]
    check: Callable
    progress: Callable
    observation: tuple[str, str, str] | None = None
    template: str = ""
    provenance: dict = field(default_factory=dict)
    history: list[dict] = field(default_factory=list)
    recommendations: list[tuple[str, str]] = field(default_factory=list)
    started: float = field(default_factory=monotonic)
    steps: list[tuple] = field(default_factory=list)
    tokens: tuple[int | None, int | None] = (None, None)
    rounds: int = 0
    citations: dict[UUID, str] = field(default_factory=dict)
    draft: tuple[str, str] | None = None

    async def search(self, query: str) -> dict[str, str]:
        """只读补查已授权材料，最多两轮。"""
        if self.rounds >= 2:
            raise RuntimeError("lookup limit")
        self.rounds += 1
        start = monotonic()
        rows, count, metadata = (
            await self.check(query.strip(), self.rounds + 1)
            if query.strip()
            else ({}, 0, {})
        )
        self.steps.append(
            (self.rounds, "lookup", elapsed(start), count, len(rows), count > len(rows))
        )
        self.provenance.update(metadata)
        self.texts.update(rows)
        self.progress(self.rounds, len(rows))
        return {str(k): v for k, v in rows.items()}

    def cite(self, source_id: str, quote: str) -> bool:
        """标记要在回复中逐字引用的连续原文，必须给出材料编号。"""
        try:
            sid = UUID(source_id)
        except ValueError:
            return False
        if not quote.strip() or quote not in self.texts.get(sid, ""):
            return False
        self.citations[sid] = quote
        return True

    def propose(self, title: str, body: str) -> bool:
        """提供一份待审知识草稿，不能直接入库。"""
        if self.observation or self.draft or not title.strip() or not body.strip():
            return False
        self.draft = title.strip(), body.strip()
        return True

    def recommend(self, title: str, reason: str) -> bool:
        """按推荐顺序登记一本书。title 只填书名，不加作者、序号或书名号。reason 写与本次目标相关的理由。"""
        title, reason = title.strip(), reason.strip()
        # Preserve composite titles such as 《史记》选读. Strip a repeated title
        # and author only when the bracketed title independently matches.
        match = re.fullmatch(r"([^《》]*)《([^《》]+)》", title)
        if match:
            prefix, book = (part.strip() for part in match.groups())
            if not prefix or prefix.startswith((book + "：", book + ":")):
                title = book
        if (
            self.scenario != "recommend"
            or not title
            or not reason
            or len(self.recommendations) >= 3
        ):
            return False
        if any(name == title for name, _ in self.recommendations):
            return False
        self.recommendations.append((title, reason))
        return True

    def observe(self, category: str, statement: str, scope: str = "") -> bool:
        """仅在读者要求记录明确表达的学习目标、背景或偏好时，提交待审画像。category 取 goal、background 或 preference。"""
        if (
            self.draft
            or self.observation
            or category not in ("goal", "background", "preference")
            or not statement.strip()
        ):
            return False
        self.observation = category, statement.strip(), scope.strip()
        return True
