import pytest
from flask import Flask

from shared.auth import Principal, init_auth, register_authenticator, require_role
from shared.problem_details import register_problem_details


def _app(authenticators=()):
    app = Flask(__name__)
    register_problem_details(app)
    init_auth(app)
    for authenticate in authenticators:
        register_authenticator(app, authenticate)

    @app.get("/admin")
    @require_role("admin")
    def admin():
        return {"ok": True}
    return app


def as_(name, role):
    return lambda request: Principal(name, role)


def test_with_no_authenticator_everything_is_401():
    # Until PLAN 1.2 there is none: nothing protected is reachable.
    assert _app().test_client().get("/admin").status_code == 401


def test_the_role_is_enforced():
    assert _app([as_("ana@HOME", "operator")]).test_client().get("/admin").status_code == 403
    assert _app([as_("ana@HOME", "admin")]).test_client().get("/admin").status_code == 200


@pytest.mark.parametrize("name", ["root@HOME.EXAMPLE.LOCAL", "root", "root/admin@HOME"])
def test_root_is_refused_even_as_admin(name):
    response = _app([as_(name, "admin")]).test_client().get("/admin")
    assert response.status_code == 403
    assert "root" in response.get_json()["detail"]


def test_a_name_that_only_starts_with_root_is_not_root():
    assert _app([as_("rootless@HOME", "admin")]).test_client().get("/admin").status_code == 200
