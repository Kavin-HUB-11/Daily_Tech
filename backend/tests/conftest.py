import os
import tempfile

# Must be set before app modules are imported, because settings are read at import time.
_TMP_DB = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["TECH_RADAR_DATABASE_URL"] = f"sqlite:///{_TMP_DB}"
os.environ["TECH_RADAR_HTTP_RETRIES"] = "2"
os.environ["TECH_RADAR_LOG_LEVEL"] = "WARNING"
os.environ["TECH_RADAR_PAGE_MIN_INTERVAL"] = "0"

import pathlib  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture(autouse=True)
def offline_public_dns(monkeypatch):
    """Tests never hit DNS. Any hostname resolves to a public documentation address, so
    URL-policy checks pass for test hosts. Tests of rejection supply their own resolver."""
    import app.processing.fetch as fetch_module

    monkeypatch.setattr(fetch_module, "system_resolver", lambda host: ["93.184.216.34"])


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture
def session():
    s: Session = SessionLocal()
    try:
        yield s
    finally:
        s.close()
