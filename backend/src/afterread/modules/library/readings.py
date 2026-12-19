def allow_next_reading(active_id: str | None, pause_id: str | None) -> bool:
    return active_id == pause_id
