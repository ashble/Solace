from alembic import context
from flask import current_app

migration = current_app.extensions["migrate"]
engine = migration.db.engine
metadata = migration.db.metadata


def run_migrations(connection=None):
    options = dict(migration.configure_args)
    if connection is None:
        options.update(dialect_name=engine.dialect.name, literal_binds=True)
    else:
        options["connection"] = connection
    context.configure(target_metadata=metadata, **options)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations()
else:
    with engine.connect() as connection:
        run_migrations(connection)
