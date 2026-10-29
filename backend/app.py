"""The Flask application factory."""

import logging

from flask import Flask

from config import Settings
from infrastructure.database import db, migrate
from infrastructure.kerberos import KerberosService
from infrastructure.queue import init_queue
from infrastructure.redis import init_redis
from shared.auth import init_auth, register_authenticator
from shared.problem_details import register_problem_details


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or Settings.from_environment()
    logging.basicConfig(level=settings.log_level)
    logging.getLogger("httpx").setLevel(logging.WARNING)   # one line per Incus request is noise

    app = Flask(__name__)
    app.config.update(settings.flask_config())
    app.extensions["corral_settings"] = settings

    import models  # noqa: F401  (registers every model on db.metadata)

    db.init_app(app)
    migrate.init_app(app, db)
    init_redis(app)
    init_queue(app)
    register_problem_details(app)
    init_auth(app)
    from domains.identity import authenticators
    app.extensions[authenticators.KERBEROS] = KerberosService(settings.kerberos_service,
                                                             settings.kerberos_keytab)
    for authenticate in authenticators.ALL:
        register_authenticator(app, authenticate)
    from domains.identity.cli import roles_cli
    app.cli.add_command(roles_cli)
    from domains.cluster.cli import cluster_cli
    app.cli.add_command(cluster_cli)

    from infrastructure.websocket import SERVER_OPTIONS, sock
    app.config.setdefault("SOCK_SERVER_OPTIONS", SERVER_OPTIONS)
    sock.init_app(app)
    from api import api_v1
    app.register_blueprint(api_v1)
    from panel import register_panel
    register_panel(app)
    return app
