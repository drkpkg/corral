"""The `/api/v1/` blueprint. Each domain's routes live in their own `<name>_api.py` module."""

from flask import Blueprint

api_v1 = Blueprint("api_v1", __name__, url_prefix="/api/v1")

from api import (  # noqa: E402,F401  (register routes on api_v1)
    auth_api,
    backups_api,
    cluster_api,
    health_api,
    instances_api,
    members_api,
    monitor_api,
    stacks_api,
)
