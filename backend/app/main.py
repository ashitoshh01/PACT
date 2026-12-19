from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.agent.llm_provider import check_llm_status
from app.api import (
    access,
    agents,
    auth,
    automations,
    connectors,
    conversations,
    events,
    incidents,
    knowledge,
    mcp,
    policies,
    tasks,
)
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine, get_db
from app.seed.seed_data import sync_system_definitions
from app.services.automation_service import (
    shutdown_automation_scheduler,
    start_automation_scheduler,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_settings().validate_production_security()
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        sync_system_definitions(db)
    start_automation_scheduler()
    try:
        yield
    finally:
        shutdown_automation_scheduler()


def _resolve_static_dir(configured_dir: str) -> Path | None:
    candidates = []
    if configured_dir:
        candidates.append(Path(configured_dir))
    candidates.append(Path("/app/static_frontend"))
    for candidate in candidates:
        if candidate.is_dir() and (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="PACT V2 — Policy-Aware Control & Trust for AI Agents",
        version=settings.APP_VERSION,
        lifespan=lifespan,
    )

    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health(db: Session = Depends(get_db)):
        db.execute(text("SELECT 1"))
        llm = await check_llm_status()
        return {"status": "ok", "service": "pact-backend", "version": settings.APP_VERSION, "database": "connected", "llm": llm}

    @app.get(f"{settings.API_PREFIX}/health")
    async def api_health(db: Session = Depends(get_db)):
        return await health(db)

    app.include_router(auth.router, prefix=settings.API_PREFIX)
    app.include_router(agents.router, prefix=settings.API_PREFIX)
    app.include_router(conversations.router, prefix=settings.API_PREFIX)
    app.include_router(connectors.router, prefix=settings.API_PREFIX)
    app.include_router(access.router, prefix=settings.API_PREFIX)
    app.include_router(automations.router, prefix=settings.API_PREFIX)
    app.include_router(tasks.router, prefix=settings.API_PREFIX)
    app.include_router(events.router, prefix=settings.API_PREFIX)
    app.include_router(policies.router, prefix=settings.API_PREFIX)
    app.include_router(incidents.router, prefix=settings.API_PREFIX)
    app.include_router(knowledge.router, prefix=settings.API_PREFIX)
    app.include_router(mcp.router)

    static_dir = _resolve_static_dir(settings.STATIC_FRONTEND_DIR)
    if static_dir is not None:
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path == "api":
                raise HTTPException(status_code=404, detail="Not Found")
            target = (static_dir / full_path).resolve()
            if full_path and target.is_file() and target.is_relative_to(static_dir):
                return FileResponse(target)
            return FileResponse(static_dir / "index.html")

    return app


app = create_app()
