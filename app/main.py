"""FastAPI application factory — single process serving both API and UI (design §3)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.config import get_settings
from app.db.session import init_db

_STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: ensure data dirs + schema exist, then start the generation worker.
    settings = get_settings()
    settings.ensure_dirs()
    init_db()
    if settings.worker_enabled:
        from app.worker import start_worker

        start_worker()
    yield
    # Shutdown: stop the generation worker cleanly.
    if settings.worker_enabled:
        from app.worker import stop_worker

        stop_worker()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Style Combination Explorer", version=__version__, lifespan=lifespan)

    # Static assets (vendored JS/CSS — fully local, no CDN at runtime).
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")
    # Generated/imported images live in the external, configurable data dir.
    app.mount("/media", StaticFiles(directory=str(settings.images_dir)), name="media")
    app.mount("/thumbs", StaticFiles(directory=str(settings.thumbs_dir)), name="thumbs")

    @app.get("/healthz")
    def healthz() -> JSONResponse:  # noqa: ANN202
        return JSONResponse({"status": "ok", "version": __version__})

    from app.web.checkpoint_routes import router as checkpoint_router
    from app.web.dialin_routes import router as dialin_router
    from app.web.explore_routes import router as explore_router
    from app.web.gallery_routes import router as gallery_router
    from app.web.import_routes import router as import_router
    from app.web.insight_routes import router as insight_router
    from app.web.judge_routes import router as judge_router
    from app.web.library_routes import router as library_router
    from app.web.media_routes import router as media_router
    from app.web.queue_routes import router as queue_router
    from app.web.ranking_routes import router as ranking_router
    from app.web.routes import router as web_router
    from app.web.subject_routes import router as subject_router

    app.include_router(web_router)
    app.include_router(library_router)
    app.include_router(checkpoint_router)
    app.include_router(subject_router)
    app.include_router(judge_router)
    app.include_router(ranking_router)
    app.include_router(explore_router)
    app.include_router(import_router)
    app.include_router(dialin_router)
    app.include_router(insight_router)
    app.include_router(gallery_router)
    app.include_router(media_router)
    app.include_router(queue_router)
    return app


app = create_app()
