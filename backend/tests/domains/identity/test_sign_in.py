import logging

import pytest

from tests.domains.identity.conftest import ADMIN, BASE, ORIGIN

pytestmark = pytest.mark.postgres


def login(web, username, password, headers=ORIGIN):
    return web.post("/api/v1/auth/login", json={"username": username, "password": password},
                    headers=headers, base_url=BASE)


def test_a_signed_in_session_and_its_cookie(web, grant):
    grant("ana@HOME.TEST", "operator")
    response = login(web, "ana", "ana-pass")
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["principal"] == "ana@HOME.TEST" and body["role"] == "operator"
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Strict" in cookie
    me = web.get("/api/v1/auth/me", base_url=BASE).get_json()
    # The panel keeps the CSRF token in memory; after a reload /auth/me gives the same one back.
    assert me == {"principal": "ana@HOME.TEST", "role": "operator", "method": "session",
                  "csrf_token": body["csrf_token"]}


def test_only_a_session_gets_a_csrf_token_from_me(web, grant):
    grant("ana@HOME.TEST", "viewer")
    me = web.get("/api/v1/auth/me", headers={"Authorization": "Negotiate ticket-ana"},
                 base_url=BASE).get_json()
    assert "csrf_token" not in me


def test_a_wrong_password_is_401_and_says_nothing_about_which_part(web, grant):
    grant("ana@HOME.TEST", "viewer")
    for username, password in (("ana", "nope"), ("ghost", "nope")):
        response = login(web, username, password)
        assert response.status_code == 401
        assert response.get_json()["detail"] == "Wrong user name or password."


def test_ten_failures_stop_the_eleventh_before_the_kdc(web, kerberos):
    for _ in range(10):
        assert login(web, "ana", "nope").status_code == 401
    asked = kerberos.calls
    response = login(web, "ana", "ana-pass")
    assert response.status_code == 429
    assert kerberos.calls == asked


def test_an_unreachable_kdc_is_503_and_does_not_count(web, kerberos, grant):
    grant("ana@HOME.TEST", "viewer")
    kerberos.down = True
    for _ in range(12):
        assert login(web, "ana", "ana-pass").status_code == 503
    kerberos.down = False
    assert login(web, "ana", "ana-pass").status_code == 200


@pytest.mark.parametrize("username", ["root", "root@HOME.TEST", "root/admin@HOME.TEST"])
def test_root_is_refused_before_the_kdc_is_asked(web, kerberos, username):
    response = login(web, username, "whatever")
    assert response.status_code == 403
    assert kerberos.calls == 0


def test_a_principal_the_kdc_maps_to_root_is_refused(web, grant):
    response = login(web, "alias", "alias-pass")
    assert response.status_code == 403
    assert "Set-Cookie" not in response.headers


def test_signed_in_without_a_role_gets_no_session(web):
    response = login(web, "nora", "nora-pass")
    assert response.status_code == 403
    assert response.get_json()["title"] == "No role"
    assert "Set-Cookie" not in response.headers


def test_cross_origin_sign_in_is_refused(web, grant):
    grant("ana@HOME.TEST", "viewer")
    assert login(web, "ana", "ana-pass", headers={"Origin": "https://evil.test"}
                 ).status_code == 403


def test_the_password_never_reaches_the_log(web, grant, caplog):
    grant("ana@HOME.TEST", "viewer")
    with caplog.at_level(logging.DEBUG):
        login(web, "ana", "wrong-secret-xyz")
        login(web, "ana", "ana-pass")
    assert "wrong-secret-xyz" not in caplog.text and "ana-pass" not in caplog.text


# -- CSRF and Origin on a session -------------------------------------------------------------

@pytest.fixture
def session(web, grant):
    grant("ana@HOME.TEST", "operator")
    return login(web, "ana", "ana-pass").get_json()["csrf_token"]


def test_a_state_change_needs_the_csrf_token(web, session):
    response = web.post("/api/v1/auth/logout", headers=ORIGIN, base_url=BASE)
    assert response.status_code == 403


def test_a_state_change_needs_our_origin(web, session):
    response = web.post("/api/v1/auth/logout", base_url=BASE,
                        headers={"X-CSRF-Token": session, "Origin": "https://evil.test"})
    assert response.status_code == 403
    response = web.post("/api/v1/auth/logout", base_url=BASE, headers={"X-CSRF-Token": session})
    assert response.status_code == 403


def test_logout_ends_the_session(web, session):
    response = web.post("/api/v1/auth/logout", base_url=BASE,
                        headers={"X-CSRF-Token": session, **ORIGIN})
    assert response.status_code == 204
    assert web.get("/api/v1/auth/me", base_url=BASE).status_code == 401


def test_a_revoked_role_takes_effect_on_the_next_request(web, session, db_app, grant):
    grant("boss@HOME.TEST", "admin")
    from domains.identity import roles
    with db_app.app_context():
        roles.revoke("ana@HOME.TEST")
    response = web.get("/api/v1/auth/me", base_url=BASE)
    assert response.status_code == 403
    assert "No role" in response.get_json()["detail"]


# -- Negotiate --------------------------------------------------------------------------------

def test_negotiate_signs_in_the_cli_and_answers_for_mutual_auth(web, grant):
    grant("ana@HOME.TEST", "viewer")
    response = web.get("/api/v1/auth/me", headers={"Authorization": "Negotiate ticket-ana"},
                       base_url=BASE)
    assert response.get_json()["method"] == "negotiate"
    assert response.headers["WWW-Authenticate"] == "Negotiate bXV0dWFs"


def test_a_refused_ticket_is_401_even_with_a_good_session(web, session):
    response = web.get("/api/v1/auth/me", headers={"Authorization": "Negotiate forged"},
                       base_url=BASE)
    assert response.status_code == 401


def test_negotiate_with_an_origin_cannot_change_state(web, grant):
    grant("ana@HOME.TEST", "admin")
    response = web.put("/api/v1/auth/roles/x@HOME.TEST", json={"role": "viewer"}, base_url=BASE,
                       headers={"Authorization": "Negotiate ticket-ana", **ORIGIN})
    assert response.status_code == 403


def test_an_anonymous_401_offers_negotiate(web):
    response = web.get("/api/v1/auth/me", base_url=BASE)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Negotiate"


# -- machine tokens ---------------------------------------------------------------------------

def test_a_machine_token_is_shown_once_and_then_works(web):
    created = web.post("/api/v1/auth/tokens", json={"name": "watchdog", "role": "viewer",
                                                    "days": 30}, headers=ADMIN, base_url=BASE)
    assert created.status_code == 201
    token = created.get_json()["token"]
    assert token.startswith("corral_")
    assert token not in web.get("/api/v1/auth/tokens", headers=ADMIN,
                                base_url=BASE).get_data(as_text=True)
    me = web.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}, base_url=BASE)
    assert me.get_json() == {"principal": "token:watchdog", "role": "viewer", "method": "token"}

    assert web.delete("/api/v1/auth/tokens/watchdog", headers=ADMIN,
                      base_url=BASE).status_code == 204
    assert web.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"},
                   base_url=BASE).status_code == 401


@pytest.mark.parametrize("days", [0, 366, None, "30"])
def test_every_token_expires_within_a_year(web, days):
    response = web.post("/api/v1/auth/tokens", json={"name": "x", "role": "viewer",
                                                     "days": days}, headers=ADMIN, base_url=BASE)
    assert response.status_code == 422


def test_an_unknown_token_is_401(web):
    response = web.get("/api/v1/auth/me", headers={"Authorization": "Bearer corral_nope"},
                       base_url=BASE)
    assert response.status_code == 401


# -- the role map -----------------------------------------------------------------------------

def test_the_last_admin_cannot_be_removed_or_demoted(web, grant):
    grant("boss@HOME.TEST", "admin")
    assert web.delete("/api/v1/auth/roles/boss@HOME.TEST", headers=ADMIN,
                      base_url=BASE).status_code == 409
    assert web.put("/api/v1/auth/roles/boss@HOME.TEST", json={"role": "viewer"}, headers=ADMIN,
                   base_url=BASE).status_code == 409
    grant("ana@HOME.TEST", "admin")
    assert web.delete("/api/v1/auth/roles/boss@HOME.TEST", headers=ADMIN,
                      base_url=BASE).status_code == 204


@pytest.mark.parametrize("principal", ["root@HOME.TEST", "root/admin@HOME.TEST", "nobody"])
def test_root_and_malformed_principals_get_no_role(web, principal):
    response = web.put(f"/api/v1/auth/roles/{principal}", json={"role": "viewer"}, headers=ADMIN,
                       base_url=BASE)
    assert response.status_code == 422


def test_the_server_shell_grants_the_first_admin(db_app):
    runner = db_app.test_cli_runner()
    result = runner.invoke(args=["roles", "grant", "first@HOME.TEST", "admin"])
    assert result.exit_code == 0, result.output
    assert runner.invoke(args=["roles", "list"]).output.strip() == "first@HOME.TEST\tadmin"
    refused = runner.invoke(args=["roles", "grant", "root@HOME.TEST", "admin"])
    assert refused.exit_code != 0
