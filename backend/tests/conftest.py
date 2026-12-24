import os

import psycopg2
import pytest
from flask_migrate import upgrade
from sqlalchemy import text

from app import create_app
from config import Settings
from infrastructure.database import db
from shared.auth import Principal, register_authenticator

DEV_SERVER = "postgresql://corral:corral-dev-only@127.0.0.1:55432"
# Each pytest-xdist worker (gw0, gw1, ...) has its own database and its own Redis database, so
# workers never empty each other's tables. Redis has 16, which bounds the workers in the Makefile.
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "")
TEST_DATABASE = f"corral_test_{WORKER}" if WORKER else "corral_test"
TEST_DATABASE_URL = f"{DEV_SERVER}/{TEST_DATABASE}"
TEST_REDIS_URL = f"redis://127.0.0.1:56379/{15 - int(WORKER.removeprefix('gw') or 0)}"


def make_settings(**overrides) -> Settings:
    values = {
        "env": "testing",
        "database_url": TEST_DATABASE_URL,
        "redis_url": TEST_REDIS_URL,
        "secret_key": "test-only",
        "encryption_key": "dGVzdC1vbmx5LW5vdC1hLXNlY3JldC0wMDAwMDAwMDA=",
        "kerberos_service": "",
        "kerberos_keytab": "",
        "listen": "127.0.0.1:0",
        "log_level": "WARNING",
    }
    values.update(overrides)
    return Settings(**values)


def _test_header_authenticator(request):
    """Tests only: `X-Test-As: name:role`. Never registered outside tests."""
    value = request.headers.get("X-Test-As")
    if not value:
        return None
    name, role = value.rsplit(":", 1)
    return Principal(name, role)


@pytest.fixture(scope="session")
def migrated_database():
    """A scratch database, built by the real migration chain once per test session."""
    connection = psycopg2.connect(f"{DEV_SERVER}/corral")
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute(f"DROP DATABASE IF EXISTS {TEST_DATABASE}")
        cursor.execute(f"CREATE DATABASE {TEST_DATABASE}")
    connection.close()
    app = create_app(make_settings())
    with app.app_context():
        upgrade(directory=os.path.join(os.path.dirname(__file__), "..", "migrations"))
    return TEST_DATABASE_URL


@pytest.fixture
def app():
    return create_app(make_settings())


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def db_app(migrated_database):
    """An app on the migrated test database, emptied before each test, with the test-only
    authenticator."""
    app = create_app(make_settings())
    register_authenticator(app, _test_header_authenticator)
    with app.app_context():
        tables = ", ".join(t.name for t in db.metadata.sorted_tables)
        db.session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        db.session.commit()
    yield app
    # Every app has its own pool, and the workers share PostgreSQL's 100 connections.
    with app.app_context():
        db.session.remove()
        db.engine.dispose()
