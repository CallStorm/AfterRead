import asyncio
from time import monotonic
from afterread.telemetry.details import record, elapsed
import json
from contextlib import suppress
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from afterread.adapters.postgres import finish_request, reader_transaction
from afterread.api.assets import claim
from afterread.api.models import local_choice
from afterread.api.session import (
    ReaderContext,
    RequestKey,
    SessionError,
    connect,
    cookie,
)
from afterread.api.threads import Run, get_run
from afterread.companion import agent
from afterread.companion.prompts import run_template
from afterread.companion.citations import finish_answer
from afterread.companion.context import checked_inputs
from afterread.companion.memory import recall
from afterread.companion.tools import Work, origins, lookup
from afterread.modules.knowledge.confirm import lock_reader

router = APIRouter()


def stop(context, run_id, state, work=None, error=None):
    conn, reader = context
    args = reader.account_id, run_id
    lock_reader(conn, reader.account_id)
    updated = conn.execute(
        """UPDATE ai_runs SET state=%s,finished_at=now(),lease_expires_at=NULL
        WHERE reader_id=%s AND id=%s AND state IN ('pending','running')""",
        (state, *args),
    )
    if updated.rowcount:
        conn.execute(
            "UPDATE messages SET state='interrupted' WHERE reader_id=%s AND ai_run_id=%s AND state='partial'",
            args,
        )
        conn.execute(
            "UPDATE run_inputs SET delivery=%s WHERE reader_id=%s AND ai_run_id=%s AND delivery='pending'",
            ("unknown" if state == "unknown" else "cancelled", *args),
        )
        if work:
            record(context, run_id, work, error)


@router.post(
    "/ai-runs/{ai_run_id}/cancel",
    operation_id="cancelRun",
    response_model_exclude_none=True,
)
def cancel(ai_run_id: UUID, context: ReaderContext, key: RequestKey) -> Run:
    conn, reader = context
    if not claim(conn, "cancelRun", key, str(ai_run_id)):
        lock_reader(conn, reader.account_id)
        run = get_run(ai_run_id, context)
        if run["state"] not in ("pending", "running", "cancelled"):
            raise SessionError(409, "RUN_ALREADY_FINISHED")
        stop(context, ai_run_id, "cancelled")
        finish_request(conn, "cancelRun", key, ai_run_id)
    return get_run(ai_run_id, context)


def frame(kind, **fields):
    return (
        "data: "
        + json.dumps({"type": kind, **fields}, default=str, ensure_ascii=False)
        + "\n\n"
    )


def transaction(token, fn):
    with connect() as conn, reader_transaction(conn, token) as reader:
        if not reader:
            raise SessionError(401, "SESSION_EXPIRED")
        return fn((conn, reader))


def checkpoint(
    context, run_id, message, *, delta=None, finish=None, query=None, step=None
):
    conn, reader = context
    args = reader.account_id, run_id
    texts = checked_inputs(context, run_id, before_send=True)
    if query:
        return lookup(context, run_id, query, step)
    if delta:
        conn.execute(
            "UPDATE messages SET body=coalesce(body,'')||%s WHERE reader_id=%s AND id=%s AND state='partial'",
            (delta, reader.account_id, message),
        )
    result = finish_answer(context, run_id, message, finish, texts) if finish else None
    updated = conn.execute(
        """UPDATE ai_runs SET
        lease_expires_at=CASE WHEN %s THEN NULL ELSE clock_timestamp()+interval '90 seconds' END,
        state=CASE WHEN %s THEN 'done' ELSE 'running' END,
        finished_at=CASE WHEN %s THEN clock_timestamp() ELSE NULL END
        WHERE reader_id=%s AND id=%s AND state='running' AND lease_expires_at>clock_timestamp()""",
        (bool(finish), bool(finish), bool(finish), *args),
    )
    if not updated.rowcount:
        raise SessionError(409, "RUN_EXPIRED")
    if finish:
        record(context, run_id, finish)
    return result


async def events(
    token, run, message, alias, texts, question, prep_ms, template, history, provenance
):
    rid = run["ai_run_id"]
    ids = dict(threadId=run["thread_id"], runId=rid)
    queue = asyncio.Queue()

    async def check(query=None, step=None, **kwargs):
        return await asyncio.to_thread(
            transaction,
            token,
            lambda ctx: checkpoint(ctx, rid, message, query=query, step=step, **kwargs),
        )

    def progress(number, matched):
        queue.put_nowait(
            frame(
                "CUSTOM",
                name="afterread.progress",
                value=dict(stage="lookup", round=number, matched=matched),
            )
        )

    work = Work(
        alias,
        run["scenario"],
        question,
        texts,
        check,
        progress,
        template=template,
        history=history,
        provenance=provenance,
    )

    work.steps.append((0, "prepare", prep_ms, len(texts), len(texts), False))

    async def produce():
        async for delta in agent.generate(work):
            await check(delta=delta)
            queue.put_nowait(
                frame("TEXT_MESSAGE_CONTENT", messageId=message, delta=delta)
            )
        quotes, draft = await check(finish=work)
        queue.put_nowait(frame("TEXT_MESSAGE_END", messageId=message))
        for sid in quotes:
            queue.put_nowait(
                frame(
                    "CUSTOM",
                    name="afterread.citation",
                    value=dict(messageId=message, sourceId=sid, kind="quote"),
                )
            )
        if draft:
            queue.put_nowait(
                frame(
                    "CUSTOM",
                    name="afterread.draft",
                    value=dict(draftId=draft, kind="knowledge"),
                )
            )
        queue.put_nowait(frame("RUN_FINISHED", **ids))

    task = asyncio.create_task(produce())
    task.add_done_callback(lambda _: queue.put_nowait(None))
    try:
        yield frame("RUN_STARTED", **ids)
        yield frame("TEXT_MESSAGE_START", messageId=message, role="assistant")
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=3)
            except TimeoutError:
                if not task.done():
                    await check()
                    yield ": heartbeat\n\n"
                continue
            if item is None:
                break
            yield item
        await task
    except Exception as exc:
        known_failure = (
            isinstance(exc, SessionError)
            and exc.status in (403, 409)
            and exc.code != "RUN_EXPIRED"
        ) or isinstance(exc, agent.Rejected)
        state = "failed" if known_failure else "unknown"
        error = (
            "GATEWAY_REJECTED" if isinstance(exc, agent.Rejected) else "RUN_INTERRUPTED"
        )
        with suppress(Exception):
            await asyncio.to_thread(
                transaction,
                token,
                lambda ctx: stop(
                    ctx,
                    rid,
                    state,
                    work,
                    error,
                ),
            )
        yield frame(
            "RUN_ERROR", code="RUN_INTERRUPTED", message="回答已中断，请核对保存状态。"
        )
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task


class EventStream(StreamingResponse):
    media_type = "text/event-stream"


@router.post(
    "/ai-runs/{ai_run_id}/stream",
    operation_id="streamRun",
    response_class=EventStream,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
def stream(ai_run_id: UUID, request: Request, context: ReaderContext):
    conn, reader = context
    owner = reader.account_id
    lock_reader(conn, owner)
    run = get_run(ai_run_id, context)
    if run["state"] != "pending":
        raise SessionError(409, "RUN_ALREADY_STARTED")
    start = monotonic()
    texts = checked_inputs(context, ai_run_id, before_send=True)
    history, compressed, goals_added = recall(context, ai_run_id, texts)
    if history or goals_added:
        texts = checked_inputs(context, ai_run_id, before_send=True)
        for source in compressed:
            texts.pop(source)
    alias = local_choice(conn, "chat").alias
    updated = conn.execute(
        """UPDATE ai_runs SET state='running',started_at=clock_timestamp(),
        lease_expires_at=clock_timestamp()+interval '90 seconds'
        WHERE reader_id=%s AND id=%s AND state='pending'""",
        (owner, ai_run_id),
    )
    if not updated.rowcount:
        raise SessionError(409, "RUN_ALREADY_STARTED")
    thread = run["thread_id"]
    message = conn.execute(
        """INSERT INTO messages(reader_id,thread_id,seq,speaker,state,ai_run_id)
        SELECT %s,%s,coalesce(max(seq),0)+1,'assistant','partial',%s FROM messages
        WHERE reader_id=%s AND thread_id=%s RETURNING id""",
        (owner, thread, ai_run_id, owner, thread),
    ).fetchone()[0]
    question = conn.execute(
        "SELECT id FROM sources WHERE reader_id=%s AND message_id=%s",
        (owner, run["question_message_id"]),
    ).fetchone()[0]
    return EventStream(
        events(
            cookie(request),
            run,
            message,
            alias,
            texts,
            question,
            elapsed(start),
            run_template(conn, owner, ai_run_id),
            history,
            origins(context, texts)
            if conn.execute(
                "SELECT 1 FROM threads WHERE reader_id=%s AND id=%s AND scope='library'",
                (owner, thread),
            ).fetchone()
            else {},
        ),
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
