import os
import sys
from pathlib import Path

# Tests must not depend on a real external database.
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_taskflow.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ALGORITHM", "HS256")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "60")
os.environ.setdefault("RESET_TOKEN_IN_RESPONSE", "false")
# La suite funcional no debe agotar límites por compartir IP de TestClient;
# los límites se prueban explícitamente en test_security_controls.py.
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
os.environ.setdefault("TRUST_PROXY_HEADERS", "false")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from fastapi.testclient import TestClient

from app.db.database import Base, engine, SessionLocal
from app.main import app
from app.db.dependencies import get_db


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
