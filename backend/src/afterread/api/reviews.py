from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import AwareDatetime, BaseModel, model_validator

from afterread.adapters.postgres import finish_request
from afterread.api.assets import claim
from afterread.api.cards import VERSION, CardVersion, Schedule, lock_card
from afterread.api.library import Input, Limit, Page, Text, one, page
from afterread.api.session import ReaderContext, RequestKey, SessionError
from afterread.modules.knowledge.confirm import lock_reader
from afterread.modules.reading.visibility import require_history, safe_question
from afterread.modules.reviews.schedule import can_advance

router = APIRouter()


class ScheduleEdit(Input):
    state: Literal["active", "paused", "stopped"]
    next_due_at: AwareDatetime | None = None
    expected_revision: Text | None = None

    @model_validator(mode="after")
    def validate_due(self):
        if self.state == "active" and not self.next_due_at:
            raise ValueError("Missing due time")
        return self


class DueCard(BaseModel):
    card_id: UUID
    due_at: datetime


class FollowUp(BaseModel):
    practice_id: UUID
    due_at: datetime


class Today(BaseModel):
    reviews: list[DueCard]
    followups: list[FollowUp]
    open_attempt_ids: list[UUID] | None = None


class Start(Input):
    mode: Literal["due", "self"]


class SafeQuestion(BaseModel):
    attempt_id: UUID
    question: str
    started_at: datetime
    hint_used: bool


class Hint(BaseModel):
    hint: str


class Answer(Input):
    answer: Text


class AttemptResult(BaseModel):
    attempt_id: UUID
    source_id: UUID
    card_id: UUID
    card_version_id: UUID
    question: str
    answer: str
    answered_at: datetime
    schedule_effect: Literal[
        "advanced", "stale_version", "already_advanced", "unscheduled", "inactive"
    ]
    next_due_at: datetime | None = None


class Comparison(BaseModel):
    attempt: AttemptResult
    version: CardVersion | None = None
    version_available: bool
    current_changed: bool


@router.put(
    "/cards/{card_id}/schedule",
    operation_id="setSchedule",
    response_model_exclude_none=True,
)
def set_schedule(
    card_id: UUID, body: ScheduleEdit, context: ReaderContext, key: RequestKey
) -> Schedule:
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    card = lock_card(context, card_id)
    previous = card["schedule"] or {}
    if claim(conn, "setSchedule", key, f"{card_id}:{body.model_dump_json()}"):
        return previous
    if previous.get("revision") != body.expected_revision or (
        card["archived"] and body.state == "active"
    ):
        raise SessionError(409, "REVISION_CONFLICT")
    due = body.next_due_at or previous.get("next_due_at")
    result = one(
        conn,
        """
        INSERT INTO review_schedules(reader_id,card_id,state,next_due_at)
        VALUES(%s,%s,%s,%s)
        ON CONFLICT(reader_id,card_id) DO UPDATE SET state=excluded.state,
            next_due_at=excluded.next_due_at,revision=gen_random_uuid(),updated_at=clock_timestamp()
        RETURNING card_id,state,next_due_at,completed_count,last_answered_at,revision::text
    """,
        (owner, card_id, body.state, None if body.state == "stopped" else due),
    )
    finish_request(conn, "setSchedule", key, card_id)
    return result


@router.get("/today", operation_id="getToday")
def today(context: ReaderContext) -> Today:
    conn, reader = context
    rows = conn.execute(
        """
        SELECT r.card_id,r.next_due_at FROM review_schedules r JOIN cards c
          ON (c.reader_id,c.id)=(r.reader_id,r.card_id)
        WHERE r.reader_id=%s AND r.state='active' AND r.next_due_at<=now()
          AND c.deleted_at IS NULL AND c.archived_at IS NULL
        ORDER BY r.next_due_at,r.card_id
    """,
        (reader.account_id,),
    )
    attempts = conn.execute(
        """
        SELECT a.id FROM review_attempts a JOIN cards c
          ON (c.reader_id,c.id)=(a.reader_id,a.card_id)
        WHERE a.reader_id=%s AND a.answered_at IS NULL AND a.left_at IS NULL
          AND c.deleted_at IS NULL ORDER BY a.started_at DESC,a.id DESC
    """,
        (reader.account_id,),
    )
    return Today(
        reviews=[DueCard(card_id=c, due_at=d) for c, d in rows],
        followups=[
            FollowUp(practice_id=pid, due_at=due)
            for pid, due in conn.execute(
                """SELECT id,next_followup_at FROM practices
                WHERE reader_id=%s AND state<>'stopped' AND deleted_at IS NULL
                AND next_followup_at<=now() ORDER BY next_followup_at,id""",
                (reader.account_id,),
            )
        ],
        open_attempt_ids=[row[0] for row in attempts],
    )


@router.post("/cards/{card_id}/attempts", operation_id="startAttempt", status_code=201)
def start(card_id: UUID, body: Start, context: ReaderContext, key: RequestKey) -> SafeQuestion:
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    prior = claim(conn, "startAttempt", key, f"{card_id}:{body.mode}")
    if prior:
        return load_question(prior, context)
    card = lock_card(context, card_id)
    due = revision = None
    if body.mode == "due":
        schedule = card["schedule"]
        if card["archived"] or not schedule or schedule["state"] != "active":
            raise SessionError(409, "REVISION_CONFLICT")
        plan = Schedule(**schedule)
        due, revision = plan.next_due_at, plan.revision
        if due > conn.execute("SELECT clock_timestamp()").fetchone()[0]:
            raise SessionError(409, "REVISION_CONFLICT")
    result = one(
        conn,
        """
        INSERT INTO review_attempts(reader_id,card_id,card_version_id,question,scheduled_for,schedule_revision)
        VALUES(%s,%s,%s,%s,%s,%s) RETURNING id AS attempt_id,question,started_at,hint_used
    """,
        (owner, card_id, card["version_id"], safe_question(card), due, revision),
    )
    finish_request(conn, "startAttempt", key, result["attempt_id"])
    return result


@router.get("/attempts/{attempt_id}", operation_id="getQuestion")
def question(attempt_id: UUID, context: ReaderContext) -> SafeQuestion:
    row = load_question(attempt_id, context)
    if row["answered_at"] or row["left_at"]:
        raise SessionError(409, "REVISION_CONFLICT")
    return SafeQuestion(**row)


def load_question(attempt_id, context):
    conn, reader = context
    return one(
        conn,
        """
        SELECT a.id AS attempt_id,a.question,a.started_at,a.hint_used,a.answered_at,a.left_at
        FROM review_attempts a JOIN cards c ON (c.reader_id,c.id)=(a.reader_id,a.card_id)
        WHERE a.reader_id=%s AND a.id=%s AND c.deleted_at IS NULL
    """,
        (reader.account_id, attempt_id),
    )


@router.post("/attempts/{attempt_id}/hint", operation_id="requestHint")
def hint(attempt_id: UUID, context: ReaderContext, key: RequestKey, leave: bool = False) -> Hint:
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    load_question(attempt_id, context)
    if not claim(conn, "requestHint", key, f"{attempt_id}:{leave}"):
        if not conn.execute(
            """
            UPDATE review_attempts SET hint_used=true,
                left_at=CASE WHEN %s THEN clock_timestamp() END
            WHERE reader_id=%s AND id=%s AND answered_at IS NULL AND left_at IS NULL
        """,
            (leave, owner, attempt_id),
        ).rowcount:
            raise SessionError(409, "REVISION_CONFLICT")
        finish_request(conn, "requestHint", key, attempt_id)
    if leave:
        return Hint(hint="已退出温习。")
    return Hint(hint="先回想当时遇到的具体情境，再想想哪个细节让你改变了判断。")


RESULT = """
    SELECT a.id AS attempt_id,a.card_id,a.card_version_id,a.question,a.answer,
        a.answered_at,a.schedule_effect,a.next_due_at,s.id AS source_id
    FROM review_attempts a JOIN sources s ON (s.reader_id,s.attempt_id)=(a.reader_id,a.id)
    WHERE a.reader_id=%s AND a.answered_at IS NOT NULL
        AND s.deleted_at IS NULL AND s.invalidated_at IS NULL
"""


def effect(attempt, card, plan):
    if attempt["scheduled_for"] is None:
        return "unscheduled"
    if attempt["card_version_id"] != card["version_id"]:
        return "stale_version"
    if not plan or plan.state != "active" or card["archived"]:
        return "inactive"
    if can_advance(
        str(attempt["schedule_revision"]) == plan.revision,
        str(attempt["card_version_id"]),
        str(card["version_id"]),
        attempt["scheduled_for"].isoformat(),
        plan.next_due_at.isoformat(),
    ):
        return "advanced"
    return "already_advanced"


@router.put(
    "/attempts/{attempt_id}/answer",
    operation_id="answerQuestion",
    response_model_exclude_none=True,
)
def answer(
    attempt_id: UUID, body: Answer, context: ReaderContext, key: RequestKey
) -> AttemptResult:
    conn, reader = context
    owner = reader.account_id
    args = owner, attempt_id
    lock_reader(conn, owner)
    replay = claim(conn, "answerQuestion", key, f"{attempt_id}:{body.model_dump_json()}")
    attempt = one(
        conn,
        "SELECT * FROM review_attempts WHERE reader_id=%s AND id=%s FOR UPDATE",
        args,
    )
    if attempt["left_at"]:
        raise SessionError(409, "REVISION_CONFLICT")
    if attempt["answered_at"]:
        if attempt["answer"] != body.answer:
            raise SessionError(409, "REVISION_CONFLICT")
    else:
        card_id = attempt["card_id"]
        card = lock_card(context, card_id)
        plan = Schedule(**card["schedule"]) if card["schedule"] else None
        outcome = effect(attempt, card, plan)
        answered = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        due = plan.next_due_at if plan else None
        if outcome == "advanced":
            due = answered + timedelta(days=30 if plan.completed_count else 7)
            conn.execute(
                """
                UPDATE review_schedules SET next_due_at=%s,last_answered_at=%s,
                  completed_count=completed_count+1,revision=gen_random_uuid(),updated_at=clock_timestamp()
                WHERE reader_id=%s AND card_id=%s
            """,
                (due, answered, owner, card_id),
            )
        conn.execute(
            """
            UPDATE review_attempts SET answer=%s,answered_at=%s,schedule_effect=%s,next_due_at=%s
            WHERE reader_id=%s AND id=%s
        """,
            (body.answer, answered, outcome, due, *args),
        )
        conn.execute("INSERT INTO sources(reader_id,attempt_id) VALUES(%s,%s)", args)
    if not replay:
        finish_request(conn, "answerQuestion", key, attempt_id)
    return one(conn, RESULT + " AND a.id=%s", args)


@router.get(
    "/attempts/{attempt_id}/comparison",
    operation_id="compareAnswer",
    response_model_exclude_none=True,
)
def compare(attempt_id: UUID, context: ReaderContext) -> Comparison:
    conn, reader = context
    owner = reader.account_id
    args = owner, attempt_id
    attempt = one(
        conn,
        "SELECT card_id,answered_at FROM review_attempts WHERE reader_id=%s AND id=%s",
        args,
    )
    if not attempt["answered_at"]:
        raise SessionError(409, "ANSWER_REQUIRED")
    require_history(conn, owner, attempt["card_id"])
    result = one(conn, RESULT + " AND a.id=%s", args)
    latest = conn.execute(
        """
        SELECT id FROM card_versions WHERE reader_id=%s AND card_id=%s ORDER BY version_no DESC LIMIT 1
    """,
        (owner, attempt["card_id"]),
    ).fetchone()[0]
    try:
        version = one(conn, VERSION + " AND v.id=%s", (owner, result["card_version_id"]))
    except SessionError as exc:
        if exc.status != 404:
            raise
        version = None
    return Comparison(
        attempt=result,
        version=version,
        version_available=version is not None,
        current_changed=latest != result["card_version_id"],
    )


@router.get(
    "/cards/{card_id}/answers",
    operation_id="listAnswers",
    response_model_exclude_none=True,
)
def history(
    card_id: UUID,
    request: Request,
    context: ReaderContext,
    cursor: str | None = None,
    limit: Limit = 20,
) -> Page[AttemptResult]:
    conn, reader = context
    args = reader.account_id, card_id
    one(
        conn,
        "SELECT id FROM cards WHERE reader_id=%s AND id=%s AND deleted_at IS NULL",
        args,
    )
    require_history(conn, *args)
    return page(
        conn,
        request,
        cursor,
        limit,
        RESULT + " AND a.card_id=%s",
        args,
        "a.answered_at,a.id",
        ("answered_at", "attempt_id"),
    )
