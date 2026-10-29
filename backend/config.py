"""
Settings, read from the environment once, at startup.

Every setting is documented in corral.env.example and must reach the application
(make check-settings). Outside development and tests, a missing required setting stops the
process instead of falling back to a default: OSaaS shipped a default SECRET_KEY, which every
installation that forgot to set one shared.
"""

import os
from dataclasses import dataclass

ENVIRONMENTS = ("development", "testing", "production")

_DEVELOPMENT_DEFAULTS = {
    "CORRAL_DATABASE_URL": "postgresql://corral:corral-dev-only@127.0.0.1:55432/corral",
    "CORRAL_REDIS_URL": "redis://127.0.0.1:56379/0",
    "CORRAL_SECRET_KEY": "development-only-not-a-secret",
    # A Fernet key (32 bytes, urlsafe base64). Development and tests only.
    "CORRAL_ENCRYPTION_KEY": "ZGV2ZWxvcG1lbnQtb25seS1ub3QtYS1zZWNyZXQtMDA=",
}
_REQUIRED = ("CORRAL_DATABASE_URL", "CORRAL_REDIS_URL", "CORRAL_SECRET_KEY",
             "CORRAL_ENCRYPTION_KEY")


class ConfigError(RuntimeError):
    """A setting is missing or invalid; the process must not start."""


@dataclass(frozen=True)
class Settings:
    env: str
    database_url: str
    redis_url: str
    secret_key: str
    encryption_key: str
    kerberos_service: str
    kerberos_keytab: str
    listen: str
    log_level: str

    @classmethod
    def from_environment(cls, environ=None) -> "Settings":
        environ = os.environ if environ is None else environ
        env = environ.get("CORRAL_ENV", "development")
        if env not in ENVIRONMENTS:
            raise ConfigError(f"CORRAL_ENV must be one of {', '.join(ENVIRONMENTS)}, not {env!r}")

        def read(name: str) -> str:
            value = environ.get(name, "")
            if not value and env != "production":
                value = _DEVELOPMENT_DEFAULTS.get(name, "")
            if not value and name in _REQUIRED:
                raise ConfigError(f"{name} is required when CORRAL_ENV={env}")
            return value

        settings = cls(
            env=env,
            database_url=read("CORRAL_DATABASE_URL"),
            redis_url=read("CORRAL_REDIS_URL"),
            secret_key=read("CORRAL_SECRET_KEY"),
            encryption_key=read("CORRAL_ENCRYPTION_KEY"),
            kerberos_service=environ.get("CORRAL_KERBEROS_SERVICE", ""),
            kerberos_keytab=environ.get("CORRAL_KERBEROS_KEYTAB", ""),
            listen=environ.get("CORRAL_LISTEN", "127.0.0.1:7443"),
            log_level=environ.get("CORRAL_LOG_LEVEL", "INFO").upper(),
        )
        if env == "production":
            for name in ("CORRAL_KERBEROS_SERVICE", "CORRAL_KERBEROS_KEYTAB"):
                if not environ.get(name):
                    raise ConfigError(f"{name} is required when CORRAL_ENV=production: "
                                      f"without it nobody can sign in (ADR 0011)")
            for name, value in (("CORRAL_SECRET_KEY", settings.secret_key),
                                ("CORRAL_ENCRYPTION_KEY", settings.encryption_key)):
                if value == _DEVELOPMENT_DEFAULTS[name]:
                    raise ConfigError(f"{name} is the development value")
        return settings

    def flask_config(self) -> dict:
        return {
            "SECRET_KEY": self.secret_key,
            "SQLALCHEMY_DATABASE_URI": self.database_url,
            "SQLALCHEMY_TRACK_MODIFICATIONS": False,
            "SQLALCHEMY_ENGINE_OPTIONS": {"pool_pre_ping": True},
            "TESTING": self.env == "testing",
        }
