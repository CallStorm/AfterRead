import asyncio

from fastapi import Depends, FastAPI, Response

from afterread.api.assets import router as assets_router
from afterread.api.cards import router as cards_router
from afterread.api.drafts import router as drafts_router
from afterread.api.errors import install_handlers, problem_response
from afterread.api.events import router as events_router
from afterread.api.health import database_ready
from afterread.api.jobs import router as jobs_router
from afterread.api.search import router as search_router
from afterread.api.library import router as library_router
from afterread.api.members import router as members_router
from afterread.api.models import router as models_router
from afterread.api.recognition import router as recognition_router
from afterread.api.threads import router as threads_router
from afterread.api.profile import router as profile_router
from afterread.api.recommendations import router as recommendations_router
from afterread.api.details import router as details_router
from afterread.api.grants import router as grants_router
from afterread.api.notes import router as notes_router
from afterread.api.practices import router as practices_router
from afterread.api.recovery import router as recovery_router
from afterread.api.reviews import router as reviews_router
from afterread.api.session import SessionError, protect, router
from afterread.api.sources import router as sources_router
from afterread.settings import database_url

READY_TIMEOUT_SECONDS = 3


def create_app() -> FastAPI:
    app = FastAPI(openapi_url=None)
    install_handlers(app)
    url = database_url()
    app.include_router(models_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(recognition_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(profile_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(recommendations_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(details_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(threads_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(events_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(grants_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(practices_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(reviews_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(cards_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(drafts_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(jobs_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(search_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(members_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(recovery_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(notes_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(sources_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(library_router, prefix="/api/v1", dependencies=[Depends(protect)])
    app.include_router(assets_router, prefix="/api/v1", dependencies=[Depends(protect)])

    @app.exception_handler(SessionError)
    async def session_error(request, exc: SessionError):
        return problem_response(exc.status, exc.code)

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
