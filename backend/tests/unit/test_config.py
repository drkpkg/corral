import pytest

from config import ConfigError, Settings

PRODUCTION = {
    "CORRAL_ENV": "production",
    "CORRAL_DATABASE_URL": "postgresql://corral@db/corral",
    "CORRAL_REDIS_URL": "redis://redis/0",
    "CORRAL_SECRET_KEY": "a-real-secret",
    "CORRAL_ENCRYPTION_KEY": "cmVhbC1rZXktZm9yLXRlc3RzLW9ubHktMDAwMDAwMDA=",
    "CORRAL_KERBEROS_SERVICE": "HTTP/corral.home.test@HOME.TEST",
    "CORRAL_KERBEROS_KEYTAB": "/etc/corral/http.keytab",
}


def test_production_reads_every_setting():
    settings = Settings.from_environment(PRODUCTION | {"CORRAL_LISTEN": "10.0.0.5:7443"})
    assert settings.database_url == "postgresql://corral@db/corral"
    assert settings.listen == "10.0.0.5:7443"


@pytest.mark.parametrize(
    "missing",
    ["CORRAL_DATABASE_URL", "CORRAL_REDIS_URL", "CORRAL_SECRET_KEY", "CORRAL_ENCRYPTION_KEY"],
)
def test_production_refuses_to_start_without_a_required_setting(missing):
    environ = {k: v for k, v in PRODUCTION.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        Settings.from_environment(environ)


@pytest.mark.parametrize("name,value", [
    ("CORRAL_SECRET_KEY", "development-only-not-a-secret"),
    ("CORRAL_ENCRYPTION_KEY", "ZGV2ZWxvcG1lbnQtb25seS1ub3QtYS1zZWNyZXQtMDA="),
])
def test_production_refuses_the_development_keys(name, value):
    with pytest.raises(ConfigError, match=f"{name} is the development value"):
        Settings.from_environment(PRODUCTION | {name: value})


@pytest.mark.parametrize("missing", ["CORRAL_KERBEROS_SERVICE", "CORRAL_KERBEROS_KEYTAB"])
def test_production_refuses_to_start_without_kerberos(missing):
    environ = {k: v for k, v in PRODUCTION.items() if k != missing}
    with pytest.raises(ConfigError, match=f"{missing} is required"):
        Settings.from_environment(environ)


def test_development_falls_back_to_the_dev_services():
    settings = Settings.from_environment({})
    assert settings.env == "development"
    assert "127.0.0.1:55432" in settings.database_url


def test_an_unknown_environment_is_refused():
    with pytest.raises(ConfigError, match="CORRAL_ENV"):
        Settings.from_environment({"CORRAL_ENV": "prod"})
