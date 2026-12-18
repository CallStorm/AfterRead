import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from afterread.api.main import create_app
from checks.contract import check_operations, implemented_operations


def test_implemented_contract():
    check_operations(create_app().openapi(), implemented_operations())


class Account(BaseModel):
    account_id: str
    display_name: str
    role: str
    timezone: str


class Session(BaseModel):
    csrf_token: str
    account: Account | None = None


def session_api(method="GET", path="/api/v1/session", model=Session):
    app = FastAPI()

    @app.api_route(path, methods=[method], operation_id="getSession", response_model=model)
    def session():
        pass

    return app.openapi()


def test_only_delivered_operations_are_required():
    check_operations(session_api(), {"getSession"})
    with pytest.raises(AssertionError, match="login"):
        check_operations(session_api(), {"getSession", "login"})


@pytest.mark.parametrize("change", [{"method": "POST"}, {"path": "/session"}, {"model": Account}])
def test_detects_method_path_or_field_drift(change):
    with pytest.raises(AssertionError, match="getSession"):
        check_operations(session_api(**change), {"getSession"})
