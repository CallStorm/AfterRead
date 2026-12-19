LIMIT = 3


def retry_local(state: str, external: bool, attempts: int, limit: int) -> bool:
    return state == "failed" and not external and attempts < limit


def actions(state, attempts, kind):
    if state in ("queued", "running"):
        return ["pause", "cancel"]
    if state == "paused":
        return ["resume", "cancel"]
    if retry_local(state, kind not in ("thumbnail", "cleanup"), attempts, LIMIT):
        return ["retry_local"]
    return []
