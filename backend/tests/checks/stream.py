def resume_action(state: str) -> str:
    return {
        "pending": "ask",
        "running": "poll",
        "done": "restore",
        "unknown": "verify",
        "failed": "offer_new",
        "cancelled": "stop",
    }[state]
