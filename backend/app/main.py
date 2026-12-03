from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.agent.llm_provider import check_llm_status
from app.api import auth, events, incidents, policies, redteam, tasks
from app.core.config import get_settings
from app.core.database import Base, SessionLocal, engine, get_db
from app.seed.seed_data import seed_all


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        seed_all(db, include_demo_history=True)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="PACT — Policy-Aware Control & Trust for AI Agents",
        version=settings.APP_VERSION,
        lifespan=lifespan,
    )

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
        return {"status": "ok", "service": "pact-backend", "database": "connected", "llm": llm}

    @app.get(f"{settings.API_PREFIX}/health")
    async def api_health(db: Session = Depends(get_db)):
        return await health(db)

    app.include_router(auth.router, prefix=settings.API_PREFIX)
    app.include_router(tasks.router, prefix=settings.API_PREFIX)
    app.include_router(events.router, prefix=settings.API_PREFIX)
    app.include_router(policies.router, prefix=settings.API_PREFIX)
    app.include_router(incidents.router, prefix=settings.API_PREFIX)
    app.include_router(redteam.router, prefix=settings.API_PREFIX)

    return app


app = create_app()
