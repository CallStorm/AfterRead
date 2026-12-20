def can_compare(current: str, note_reading: str, kind: str, own: bool) -> bool:
    return own and current == note_reading and kind == "initial"


PRIOR_RUNS = """
    SELECT id FROM reading_runs
    WHERE reader_id=%s AND library_book_id=%s AND run_no<%s AND deleted_at IS NULL
"""
