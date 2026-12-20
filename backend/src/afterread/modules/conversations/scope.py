def selected_sources(
    chosen: set[str], excluded: set[str], allowed: set[str]
) -> set[str]:
    if chosen & excluded or not chosen <= allowed:
        raise ValueError("INVALID_INPUT")
    return chosen - excluded
