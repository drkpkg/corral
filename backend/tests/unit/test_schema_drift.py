import pytest
from scripts.check_schema_drift import drift
from sqlalchemy import Column, Integer, MetaData, Table

from infrastructure.database import db


@pytest.mark.postgres
def test_the_migrated_database_matches_the_models(migrated_database):
    import models  # noqa: F401
    assert drift(migrated_database, db.metadata) == []


@pytest.mark.postgres
def test_a_model_without_a_migration_is_drift(migrated_database):
    # Negative control for make check-migrations: a table the models declare and the
    # migrated database does not have.
    import models  # noqa: F401
    metadata = MetaData()
    for table in db.metadata.tables.values():
        table.to_metadata(metadata)
    Table("not_migrated_yet", metadata, Column("id", Integer, primary_key=True))
    assert [d[0] for d in drift(migrated_database, metadata)] == ["add_table"]
