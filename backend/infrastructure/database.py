"""The SQLAlchemy and Alembic handles. Models register on `db`; migrations live in migrations/."""

from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
migrate = Migrate()
