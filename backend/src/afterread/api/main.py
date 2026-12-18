import asyncio

from fastapi import FastAPI, Response

from afterread.api.errors import install_handlers, problem_response
from afterread.api.health import database_ready
from afterread.settings import database_url

READY_TIMEOUT_SECONDS = 3


def create_app() -> FastAPI:
    app = FastAPI(openapi_url=None)
    install_handlers(app)
    url = database_url()

    @app.get("/health/live", include_in_schema=False)
    async def live() -> Response:
        return Response(status_code=200)

    @app.get("/health/ready", include_in_schema=False)
    async def readiness() -> Response:
        try:
            async with asyncio.timeout(READY_TIMEOUT_SECONDS):
                ok = await asyncio.to_thread(database_ready, url)
        except TimeoutError:
            ok = False
        if not ok:
            return problem_response(503, "NOT_READY")
        return Response(status_code=200, headers={"Cache-Control": "no-store"})

    return app
