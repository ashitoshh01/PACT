from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Base declarative class for all PACT SQLAlchemy models."""


def _make_engine(database_url: str):
    is_sqlite = database_url.startswith("sqlite")
    connect_args: dict = {}
    engine_kwargs: dict = {}
    if is_sqlite:
        connect_args["check_same_thread"] = False
    else:
        connect_args.update(
            {
                "connect_timeout": 10,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            }
        )
        engine_kwargs.update(
            {
                "pool_size": 15,
                "max_overflow": 25,
                "pool_timeout": 30,
                "pool_recycle": 180,
                "pool_pre_ping": False,
            }
        )
    return create_engine(
        database_url,
        connect_args=connect_args,
        **engine_kwargs,
    )


settings = get_settings()
engine = _make_engine(settings.DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def configure_database(database_url: str) -> None:
    """Reconfigure engine and existing SessionLocal factory in place."""
    global engine
    old_engine = engine
    engine = _make_engine(database_url)
    SessionLocal.configure(bind=engine)
    old_engine.dispose()


def get_db() -> Generator[Session, None, None]:
    """Yield a database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
