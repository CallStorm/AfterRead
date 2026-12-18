from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from afterread.adapters.postgres import bind_reader
from afterread.api.errors import problem_response
from afterread.api.members import RecoveryCode
from afterread.api.session import SessionError, clear_cookie, connect, cookie
from afterread.modules.accounts.credentials import (
    hash_password, login_candidate, login_key, recovery_pair, validate_password,
)
from afterread.modules.accounts.recovery import credential_epoch
from afterread.modules.accounts.session import digest

router = APIRouter()


class NewPassword(BaseModel):
    model_config = ConfigDict(extra="forbid")
    new_password: SecretStr = Field(min_length=12, max_length=1024)

    @field_validator("new_password")
    @classmethod
    def valid_password(cls, value: SecretStr) -> SecretStr:
        validate_password(value.get_secret_value())
        return value


class Recover(NewPassword):
    login_name: str = Field(min_length=1, max_length=80)
    recovery_code: SecretStr = Field(min_length=1, max_length=128)

    @field_validator("login_name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return login_key(value)


class Reauthenticate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr = Field(min_length=1, max_length=1024)


class PasswordChange(Reauthenticate, NewPassword):
    pass


@router.post("/recoveries", operation_id="recoverAccount", response_model=RecoveryCode)
def recover_account(body: Recover, request: Request):
    anon = digest(cookie(request))
    host = request.client.host if request.client else "unknown"
    with connect() as conn:
        # Activation and recovery share anonymous device and source limits.
        # Commit the attempt before hashing, independent of the supplied name.
        allowed = conn.execute("SELECT limit_activation(%s, %s)", (anon, host)).fetchone()[0]
        if allowed is None:
            raise SessionError(403, "CSRF_INVALID")
        if not allowed:
            return problem_response(429, "RATE_LIMITED", {"Retry-After": "60"})
        salts = conn.execute("SELECT * FROM recovery_salts(%s, %s)", (body.login_name, anon)).fetchone()
        if not salts:
            raise SessionError(403, "CSRF_INVALID")
        password = body.new_password.get_secret_value()
        candidate = login_candidate(body.recovery_code.get_secret_value(), salts[0])
        previous = login_candidate(password, salts[1])
        code, recovery = recovery_pair()
        success = conn.execute(
            "SELECT recover_account(%s, %s, %s, %s, %s, %s)",
            (body.login_name, anon, candidate, previous, hash_password(password), recovery),
        ).fetchone()[0]
        if success is None:
            raise SessionError(403, "CSRF_INVALID")
        if not success:
            return problem_response(409, "RECOVERY_INVALID")
        return RecoveryCode(recovery_code=code)


def change_credential(request: Request, response: Response, current: SecretStr,
                      new_password: SecretStr | None = None):
    with connect() as conn, conn.transaction():
        reader = bind_reader(conn, cookie(request), touch=False)
        if not reader:
            raise SessionError(401, "SESSION_EXPIRED")
        if current == new_password:
            raise SessionError(422, "INVALID_REQUEST")
        salt = conn.execute("SELECT reauth_salt()").fetchone()[0]
        if salt is None:
            if conn.execute("SELECT current_reader()").fetchone()[0] is None:
                raise SessionError(401, "SESSION_EXPIRED")
            return problem_response(429, "RATE_LIMITED", {"Retry-After": "60"})
        candidate = login_candidate(current.get_secret_value(), salt)
        if new_password is None:
            code, recovery = recovery_pair()
            password = None
        else:
            password = hash_password(new_password.get_secret_value())
            recovery = None
        row = conn.execute("SELECT * FROM change_credential(%s, %s, %s)",
                           (candidate, password, recovery)).fetchone()
        if not row:
            raise SessionError(401, "SESSION_EXPIRED")
        verified, epoch = row
        if not verified:
            return problem_response(409, "INVALID_CREDENTIALS")
        if new_password is None:
            return RecoveryCode(recovery_code=code)
        if epoch != credential_epoch(reader.epoch, verified):
            raise SessionError(401, "SESSION_EXPIRED")
        clear_cookie(response)


@router.post("/me/password", operation_id="changePassword", status_code=204)
def change_password(body: PasswordChange, request: Request, response: Response):
    return change_credential(request, response, body.current_password, body.new_password)


@router.post("/me/recovery-code", operation_id="rotateRecoveryCode", response_model=RecoveryCode)
def rotate_recovery_code(body: Reauthenticate, request: Request, response: Response):
    return change_credential(request, response, body.current_password)
