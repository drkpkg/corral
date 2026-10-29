"""
Does the database at CORRAL_DATABASE_URL match the models? Exits 1 and lists the differences.

Run by make check-migrations against a scratch database that the migration chain has just built
from nothing, so it answers whether the chain produces the models' schema. A database migrated
step by step for months can be right while the chain that is meant to recreate it is wrong
(OSaaS `check_migrations_replay.sh`).
"""

import sys

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine


def drift(url: str, metadata) -> list:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return compare_metadata(MigrationContext.configure(connection), metadata)
    finally:
        engine.dispose()


def main() -> int:
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
    import models  # noqa: F401  (registers every model)
    from config import Settings
    from infrastructure.database import db

    differences = drift(Settings.from_environment().database_url, db.metadata)
    if differences:
        print("check-migrations: the migration chain does not produce the models' schema:")
        for difference in differences:
            print(f"  {difference}")
        return 1
    print(f"check-migrations: OK ({len(db.metadata.tables)} tables match)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
