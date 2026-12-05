import os
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TEST_DB_PATH = BACKEND_DIR / "test_pact_v2.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH}"
os.environ["DEMO_STEP_DELAY_SECONDS"] = "0.0"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["PRIMARY_LLM_PROVIDER"] = "deterministic"
os.environ["LLM_PROVIDER"] = "deterministic"
os.environ["AUTOMATION_SCHEDULER_ENABLED"] = "false"

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app.core.database import Base, configure_database  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed.seed_data import sync_system_definitions  # noqa: E402


@pytest.fixture(scope="function")
def db_session():
    configure_database(f"sqlite:///{TEST_DB_PATH}")
    from app.core import database as db_mod

    Base.metadata.drop_all(bind=db_mod.engine)
    Base.metadata.create_all(bind=db_mod.engine)
    with db_mod.SessionLocal() as session:
        sync_system_definitions(session)
        yield session
    if TEST_DB_PATH.exists():
        try:
            TEST_DB_PATH.unlink()
        except OSError:
            pass


@pytest.fixture(scope="function")
def client():
    configure_database(f"sqlite:///{TEST_DB_PATH}")
    from app.core import database as db_mod

    Base.metadata.drop_all(bind=db_mod.engine)
    Base.metadata.create_all(bind=db_mod.engine)
    with db_mod.SessionLocal() as session:
        sync_system_definitions(session)

    app = create_app()
    with TestClient(app) as test_client:
        yield test_client
    if TEST_DB_PATH.exists():
        try:
            TEST_DB_PATH.unlink()
        except OSError:
            pass
