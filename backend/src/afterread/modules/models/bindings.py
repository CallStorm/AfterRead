Identity = tuple[str, str, int]


def permitted_binding(expected: Identity, resolved: Identity, enabled: bool) -> bool:
    return enabled and expected == resolved
