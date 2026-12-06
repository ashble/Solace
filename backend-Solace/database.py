from alembic.migration import MigrationContext
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from extensions import db


def database_at_migration_heads(expected_heads):
    if not expected_heads:
        return False
    try:
        with db.engine.connect() as connection:
            if connection.dialect.name == "postgresql":
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                connection.exec_driver_sql("SET LOCAL statement_timeout = '2s'")
            # Reading the version table does not initialize it or invoke migration scripts.
            applied_heads = MigrationContext.configure(connection).get_current_heads()
            return frozenset(applied_heads) == expected_heads
    except SQLAlchemyError:
        return False


def database_status(error):
    state = getattr(error.orig, "sqlstate", None)
    missing_table = db.engine.dialect.name == "sqlite" and str(error.orig).startswith("no such table:")
    if state in {"42P01", "42703", "3F000"} or missing_table:
        return "Account setup is unavailable until the database migration is applied.", 503
    if isinstance(error, OperationalError) or error.connection_invalidated or (state and state.startswith("08")):
        return "The account database is temporarily unavailable.", 503
    return "The account database could not complete the request.", 500


def unique_conflict(error, index):
    if getattr(error.orig, "sqlstate", None) == "23505":
        return error.orig.diag.constraint_name == index
    if db.engine.dialect.name != "sqlite":
        return False

    # SQLite's test driver names the expression index, but reports column indexes by their columns.
    sqlite_details = {
        "uq_users_email_lower": "index 'uq_users_email_lower'",
        "uq_conversation_participants": "conversations.client_id, conversations.therapist_id",
        "uq_appointments_pending_request": "appointments.client_id, appointments.therapist_id, appointments.date, appointments.time",
        "uq_appointments_confirmed_slot": "appointments.therapist_id, appointments.date, appointments.time",
    }
    return str(error.orig) == f"UNIQUE constraint failed: {sqlite_details[index]}"
