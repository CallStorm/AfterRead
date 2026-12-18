from base64 import b64decode
from secrets import token_urlsafe
from unicodedata import normalize

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

# Any parameter change requires a login_salt migration for older PHC records.
passwords = PasswordHash((Argon2Hasher(time_cost=3, memory_cost=65536, parallelism=4),))


def login_key(value: str) -> str:
    key = normalize("NFKC", value).strip().casefold()
    if not key.isprintable() or not 1 <= len(key) <= 80:
        raise ValueError("登录名无效")
    return key


def validate_password(value: str) -> None:
    if not 12 <= len(value) <= 1024 or not value.strip():
        raise ValueError("请使用 12 至 1024 个字符的密码")


def hash_password(value: str) -> str:
    validate_password(value)
    return passwords.hash(value)


def login_candidate(value: str, salt: str) -> str:
    # PostgreSQL compares the complete encoded hash in its restricted entry point.
    return passwords.hash(value, salt=b64decode(salt + "=="))


def recovery_pair() -> tuple[str, str]:
    code = token_urlsafe(32)
    return code, passwords.hash(code)
