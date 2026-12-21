def personalize(
    confirmed: bool, enabled: bool, evidence_valid: bool, permitted: bool
) -> bool:
    return confirmed and enabled and evidence_valid and permitted
