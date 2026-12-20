def allow_vision(
    ready: bool, asset_source: str, granted_source: str, purpose: str, active: bool
) -> bool:
    return ready and active and purpose == "vision" and asset_source == granted_source
