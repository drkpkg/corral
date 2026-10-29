import pytest

from domains.identity.authenticators import KERBEROS
from infrastructure.kerberos import KerberosRefused, KerberosUnavailable
from infrastructure.redis import get_redis

BASE = "https://corral.test"
ORIGIN = {"Origin": BASE}
ADMIN = {"X-Test-As": "boss@HOME.TEST:admin"}


class FakeKerberos:
    """Users and their passwords; counts every call so tests can prove the KDC was not asked."""

    def __init__(self):
        self.passwords = {"ana": "ana-pass", "nora": "nora-pass", "alias": "alias-pass"}
        self.canonical = {"alias": "root@HOME.TEST"}   # a principal the KDC maps to root
        self.tickets = {"ticket-ana": "ana@HOME.TEST"}
        self.calls = 0
        self.down = False

    def verify_password(self, username, password):
        self.calls += 1
        if self.down:
            raise KerberosUnavailable("the KDC could not be reached")
        user = username.split("@")[0]
        if self.passwords.get(user) != password:
            raise KerberosRefused("the credentials were refused")
        return self.canonical.get(user, f"{user}@HOME.TEST")

    def accept_negotiate(self, token):
        self.calls += 1
        if token not in self.tickets:
            raise KerberosRefused("the credentials were refused")
        return self.tickets[token], "bXV0dWFs"


@pytest.fixture
def kerberos(db_app):
    fake = FakeKerberos()
    db_app.extensions[KERBEROS] = fake
    with db_app.app_context():
        redis = get_redis()
        for key in redis.scan_iter("corral:*"):
            redis.delete(key)
    return fake


@pytest.fixture
def web(db_app, kerberos):
    return db_app.test_client()


@pytest.fixture
def grant(db_app):
    def grant(principal, role):
        from domains.identity import roles
        with db_app.app_context():
            roles.grant(principal, role, "test")
    return grant
