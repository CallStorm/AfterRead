"""Only bounded metadata crosses the instrumentation boundary."""

from contextlib import suppress
from time import monotonic
from opentelemetry import trace
from psycopg.rows import dict_row


def diagnostics_visible(age_seconds: int) -> bool:
    return 0 <= age_seconds < 168 * 3600


def elapsed(start):
    return int((monotonic() - start) * 1000)


def record(context, run_id, work, error=None):
    conn, reader = context
    # A savepoint isolates measurement failures from the answer transaction.
    with suppress(Exception), conn.transaction():
        for ordinal, stage, ms, candidates, selected, truncated in [
            *work.steps,
            (3, "answer", elapsed(work.started), None, None, None),
        ]:
            inp, out, code = (
                (*work.tokens, error) if stage == "answer" else (None, None, None)
            )
            conn.execute(
                """
                INSERT INTO diagnostics(reader_id,ai_run_id,recorded_at,ordinal,stage,elapsed_ms,
                    candidate_count,selected_count,truncated,in_tokens,out_tokens,error_code)
                SELECT reader_id,id,finished_at,%s,%s,%s,%s,%s,%s,%s,%s,%s FROM ai_runs
                WHERE reader_id=%s AND id=%s AND finished_at IS NOT NULL
            """,
                (
                    ordinal,
                    stage,
                    ms,
                    candidates,
                    selected,
                    truncated,
                    inp,
                    out,
                    code,
                    reader.account_id,
                    run_id,
                ),
            )
            with suppress(Exception):
                attrs = dict(
                    stage=stage,
                    elapsed_ms=ms,
                    candidate_count=candidates,
                    selected_count=selected,
                    truncated=truncated,
                    in_tokens=inp,
                    out_tokens=out,
                    error_code=code,
                )
                trace.get_tracer("afterread").start_span(
                    "companion.step",
                    attributes={k: v for k, v in attrs.items() if v is not None},
                ).end()


def measurements(context, run_id):
    conn, reader = context
    with (
        suppress(Exception),
        conn.transaction(),
        conn.cursor(row_factory=dict_row) as cur,
    ):
        return cur.execute(
            """
            SELECT stage,elapsed_ms,binding_id,candidate_count,selected_count,truncated,in_tokens,out_tokens,error_code
            FROM diagnostics d JOIN ai_runs r ON (r.reader_id,r.id)=(d.reader_id,d.ai_run_id)
            WHERE d.reader_id=%s AND d.ai_run_id=%s
              AND recorded_at>statement_timestamp()-interval '168 hours'
              AND recorded_at<=statement_timestamp() ORDER BY ordinal
        """,
            (reader.account_id, run_id),
        ).fetchall()
    return []
