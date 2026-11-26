"""Fail-closed configuration and read-only preflight for the live test runner."""

import re
import secrets

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError


class TestTargetError(RuntimeError):
    pass


def validate_test_url(environment):
    raw = environment.get("SOLACE_TEST_DATABASE_URL", "")
    if not raw.strip():
        raise TestTargetError("Set SOLACE_TEST_DATABASE_URL explicitly.")
    if (environment.get("SOLACE_ENV", "local") != "local"
            or environment.get("SOLACE_PRODUCTION") == "1"):
        raise TestTargetError("Live testing requires local mode.")
    if any(key.upper().startswith("PG") for key in environment):
        raise TestTargetError("Remove inherited PG* settings from the test process.")
    database = environment.get("SOLACE_TEST_DATABASE", "")
    role = environment.get("SOLACE_TEST_ROLE", "")
    port = environment.get("SOLACE_TEST_PORT", "")
    if not re.fullmatch(r"solace_postgres_test_[a-z0-9_]{1,40}", database):
        raise TestTargetError("Approve an exact disposable database name with SOLACE_TEST_DATABASE.")
    if not re.fullmatch(r"solace_pgtest_[a-z0-9_]{1,40}", role):
        raise TestTargetError("Approve an exact restricted login with SOLACE_TEST_ROLE.")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1024 <= int(port) <= 65535 or int(port) == 5432:
        raise TestTargetError("Approve a separate cluster port with SOLACE_TEST_PORT.")
    try:
        url = make_url(raw)
        actual_port = url.port
    except (ArgumentError, ValueError, TypeError):
        raise TestTargetError("The test connection URL is malformed.") from None
    if url.drivername != "postgresql+psycopg":
        raise TestTargetError("The test URL must use PostgreSQL with Psycopg 3.")
    if url.host != "127.0.0.1" or url.query:
        raise TestTargetError("Use the literal IPv4 loopback address and omit all URL query options.")
    if url.database != database or actual_port != int(port) or url.username != role:
        raise TestTargetError("The test URL does not match the approved database, port, and login.")
    if not url.password:
        raise TestTargetError("The restricted test login requires a password.")
    return url


TEST_ENGINE_OPTIONS = {
    "isolation_level": "READ COMMITTED",
    "pool_size": 5,
    "max_overflow": 0,
    "pool_timeout": 5,
    "hide_parameters": True,
    "connect_args": {
        "connect_timeout": 5,
        "options": "-c search_path=public -c lock_timeout=5000 -c statement_timeout=8000 -c idle_in_transaction_session_timeout=12000",
    },
}


def verify_test_connection(connection, url):
    connection.exec_driver_sql("SET TRANSACTION READ ONLY")
    facts = connection.execute(text("""
        SELECT current_database(), host(inet_server_addr()), inet_server_port(),
               session_user, current_user, current_setting('server_version_num')::integer,
               r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls,
               EXISTS (SELECT 1 FROM pg_auth_members WHERE member = r.oid),
               d.datdba = r.oid OR has_database_privilege(current_database(), 'CREATE')
                   OR has_schema_privilege('public', 'CREATE'),
               EXISTS (SELECT 1 FROM pg_database WHERE datname = 'solace_rehearsal'),
               EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE n.nspname = 'public' AND c.relowner = r.oid)
        FROM pg_roles r JOIN pg_database d ON d.datname = current_database()
        WHERE r.rolname = current_user
    """)).one()
    if tuple(facts[:5]) != (url.database, url.host, url.port, url.username, url.username):
        raise TestTargetError("The connected server identity does not match the approved target.")
    if not 180000 <= facts[5] < 190000:
        raise TestTargetError("The test cluster must run PostgreSQL 18.")
    if any(facts[6:]):
        raise TestTargetError("The runtime role is privileged or the cluster contains rehearsal.")
    versions = connection.execute(text("SELECT version_num FROM public.alembic_version")).scalars().all()
    if versions != ["0002_auth_attempt_buckets"]:
        raise TestTargetError("The test database must be at revision 0002_auth_attempt_buckets.")


def create_live_test_app(environment):
    url = validate_test_url(environment)
    from app_factory import create_app
    from extensions import db

    engine = None
    try:
        app = create_app({
            "TESTING": True,
            "SECRET_KEY": secrets.token_hex(32),
            "SQLALCHEMY_DATABASE_URI": url,
            "SQLALCHEMY_ENGINE_OPTIONS": TEST_ENGINE_OPTIONS,
        })
        with app.app_context():
            engine = db.engine
        with engine.connect() as connection:
            verify_test_connection(connection, url)
    except (TestTargetError, SQLAlchemyError) as error:
        if engine is not None:
            engine.dispose()
        if isinstance(error, TestTargetError):
            raise
        raise TestTargetError("The approved test database could not pass read-only preflight.") from None
    return app, engine
