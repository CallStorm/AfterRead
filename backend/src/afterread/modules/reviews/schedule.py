def can_advance(
    active: bool, issued: str, latest: str, scheduled: str | None, due: str | None
) -> bool:
    return active and issued == latest and scheduled is not None and scheduled == due
