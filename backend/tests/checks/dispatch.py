def dispatch_mode(shared_transaction: bool) -> str:
    return "transaction" if shared_transaction else "outbox"
