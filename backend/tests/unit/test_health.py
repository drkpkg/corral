import pytest

from app import create_app
from tests.conftest import make_settings


@pytest.mark.postgres
def test_health_is_ok_when_both_dependencies_answer(migrated_database, client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["status"] == "ok"
    assert body["checks"] == {"database": {"status": "ok"}, "redis": {"status": "ok"}}


def test_an_unreachable_dependency_is_unknown_not_down():
    # Negative control: point both at a port nothing listens on.
    app = create_app(make_settings(
        database_url="postgresql://corral:x@127.0.0.1:1/corral?connect_timeout=1",
        redis_url="redis://127.0.0.1:1/0",
    ))
    response = app.test_client().get("/api/v1/health")
    assert response.status_code == 503
    body = response.get_json()
    assert body["status"] == "unknown"
    assert {check["status"] for check in body["checks"].values()} == {"unknown"}
