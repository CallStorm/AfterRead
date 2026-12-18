import hashlib
import hmac
import secrets
from dataclasses import dataclass
from uuid import UUID


def active_session(active: bool, account_epoch: int, token_epoch: int,
                   revoked: bool, seconds_left: int) -> bool:
    return active and account_epoch == token_epoch and not revoked and seconds_left > 0


@dataclass(frozen=True)
class Reader:
    account_id: UUID
    session_id: UUID
    epoch: int


def new_token() -> str:
    return secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf(token: str) -> str:
    return hmac.digest(token.encode(), b"afterread:csrf", "sha256").hex()


def device_label(agent: str) -> str:
    # Do not store the raw, untrusted user agent.
    for marker, label in (("Edg/", "Edge"), ("Firefox/", "Firefox"),
                          ("Chrome/", "Chrome"), ("Safari/", "Safari")):
        if marker in agent:
            return label
    return "浏览器"
