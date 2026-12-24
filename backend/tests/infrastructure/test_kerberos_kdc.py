"""
infrastructure/kerberos.py against real KDCs: throwaway MIT realms made by k5test (krb5kdc and
kadmin.local must be installed). `make verify` sets CORRAL_REQUIRE_KDC=1, so a machine without
them fails instead of skipping.
"""

import os
import shutil

import httpx
import pytest

from infrastructure.kerberos import KerberosRefused, KerberosService, KerberosUnavailable

if not shutil.which("krb5kdc"):
    if os.environ.get("CORRAL_REQUIRE_KDC"):
        raise RuntimeError("krb5kdc is not installed, and CORRAL_REQUIRE_KDC is set")
    pytest.skip("krb5kdc is not installed", allow_module_level=True)

import k5test  # noqa: E402

REALM = "CORRAL.TEST"
HOST = "corral.test"
SERVICE = f"HTTP/{HOST}@{REALM}"
CONF = {"libdefaults": {"dns_canonicalize_hostname": "false", "rdns": "false"}}


# Each pytest-xdist worker has its own ports: two KDCs on one do not start.
PORTS = 61000 + 200 * int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))


def _realm(password: str, tmp_path, name: str, portbase: int = PORTS):
    realm = k5test.K5Realm(realm=REALM, start_kadmind=False, get_creds=False, krb5_conf=CONF,
                           portbase=portbase)
    realm.addprinc("ana", password)
    realm.addprinc(f"HTTP/{HOST}")
    keytab = str(tmp_path / f"{name}.keytab")
    realm.extract_keytab(f"HTTP/{HOST}", keytab)
    return realm, keytab


@pytest.fixture
def realm(tmp_path, monkeypatch):
    realm, keytab = _realm("ana-password", tmp_path, "real")
    for key, value in realm.env.items():
        monkeypatch.setenv(key, value)
    yield realm, KerberosService(SERVICE, keytab)
    realm.stop()


def test_the_form_is_checked_against_the_keytab(realm):
    _, service = realm
    assert service.verify_password("ana", "ana-password") == f"ana@{REALM}"


@pytest.mark.parametrize("username,password", [("ana", "wrong"), ("ghost", "x")])
def test_wrong_password_and_unknown_user_are_refused(realm, username, password):
    with pytest.raises(KerberosRefused, match="refused"):
        realm[1].verify_password(username, password)


def test_an_unreachable_kdc_is_unavailable_not_refused(realm):
    k5, service = realm
    k5.stop_kdc()
    with pytest.raises(KerberosUnavailable):
        service.verify_password("ana", "ana-password")


def test_a_forged_kdc_that_knows_the_password_is_refused(realm, tmp_path, monkeypatch):
    """The reason for the keytab step (ADR 0011). A KDC the attacker runs, for the same realm,
    happily issues a TGT for the password it chose. Its ticket for HTTP/ is sealed with its own
    key, which corral's keytab does not hold."""
    _, real_service = realm
    forged, forged_keytab = _realm("attacker-chosen", tmp_path, "forged", portbase=PORTS + 100)
    try:
        for key, value in forged.env.items():
            monkeypatch.setenv(key, value)
        with pytest.raises(KerberosRefused):
            real_service.verify_password("ana", "attacker-chosen")
        # Control: the same forged KDC with its own keytab does accept, so the refusal above
        # comes from the keytab, not from a broken setup.
        assert KerberosService(SERVICE, forged_keytab).verify_password(
            "ana", "attacker-chosen") == f"ana@{REALM}"
    finally:
        forged.stop()


def test_the_cli_signs_in_with_negotiate_end_to_end(realm, db_app, monkeypatch, capsys):
    """kinit, then `corral whoami` through the real CLI code and the real app, with mutual
    authentication checked by the CLI."""
    from corral_cli.main import main
    from domains.identity import roles
    from domains.identity.authenticators import KERBEROS
    k5, service = realm
    k5.kinit(f"ana@{REALM}", "ana-password")
    db_app.extensions[KERBEROS] = service
    with db_app.app_context():
        roles.grant(f"ana@{REALM}", "viewer", "test")
    transport = httpx.WSGITransport(app=db_app)
    assert main(["--url", f"https://{HOST}", "whoami"], transport=transport) == 0
    out = capsys.readouterr().out
    assert f'"ana@{REALM}"' in out and '"negotiate"' in out


def test_the_panel_form_signs_in_end_to_end(realm, db_app):
    from domains.identity import roles
    from domains.identity.authenticators import KERBEROS
    db_app.extensions[KERBEROS] = realm[1]
    with db_app.app_context():
        roles.grant(f"ana@{REALM}", "operator", "test")
    web = db_app.test_client()
    response = web.post("/api/v1/auth/login", json={"username": "ana", "password":
                        "ana-password"}, base_url=f"https://{HOST}")
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["principal"] == f"ana@{REALM}"
