"""Pytest fixtures providing isolated SQLite database and FastAPI TestClient."""

from __future__ import annotations

import base64
import os
from collections.abc import Generator
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

_TEST_ED25519_PRIV = Ed25519PrivateKey.generate()
_TEST_ED25519_PRIV_B64 = base64.b64encode(
    _TEST_ED25519_PRIV.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
).decode("ascii")

# Set deterministic test environment before importing app modules
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("AUTO_INIT_DB", "false")
os.environ.setdefault("AUTO_SEED_ON_STARTUP", "false")
os.environ.setdefault("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-chars")
os.environ["ED25519_PRIVATE_KEY_B64"] = _TEST_ED25519_PRIV_B64
os.environ.setdefault("BOT_SERVICE_API_KEY", "test-bot-api-key")
os.environ.setdefault("BOT_INTERNAL_SECRET", "test-bot-internal-secret")
os.environ["BOT_WEBHOOK_WHATSAPP_URL"] = ""
os.environ.setdefault("SEED_DEFAULT_PASSWORD", "EvFleet@2026")

from app.core.config import get_settings
from app.db.init_db import init_db
from app.db.seed import seed_session
from app.db.session import get_db
from app.main import create_app


@pytest.fixture()
def db_session(tmp_path: Path) -> Generator[Session, None, None]:
    db_file = tmp_path / "test_evfleetos.db"
    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(test_engine, "connect")
    def _set_pragma(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()

    init_db(test_engine)
    TestingSession = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()
        test_engine.dispose()


@pytest.fixture()
def seeded_db(db_session: Session) -> Session:
    seed_session(db_session)
    return db_session


@pytest.fixture()
def client(seeded_db: Session) -> Generator[TestClient, None, None]:
    get_settings.cache_clear()
    app = create_app()

    def _override_get_db() -> Generator[Session, None, None]:
        yield seeded_db

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
