def credential_epoch(current: int, verified: bool) -> int:
    if not verified:
        raise PermissionError
    return current + 1
