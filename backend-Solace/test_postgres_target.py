import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sqlalchemy.engine import Engine

from postgres_test_target import TestTargetError, create_live_test_app, validate_test_url, verify_test_connection


DATABASE = "solace_postgres_test_offline"
ROLE = "solace_pgtest_offline"
PASSWORD = "synthetic-secret-for-redaction"
BASE = f"postgresql+psycopg://{ROLE}:{PASSWORD}@127.0.0.1:55432/{DATABASE}"
APPROVED = {
    "SOLACE_TEST_DATABASE_URL": BASE,
    "SOLACE_TEST_DATABASE": DATABASE,
    "SOLACE_TEST_ROLE": ROLE,
    "SOLACE_TEST_PORT": "55432",
}


class TargetValidationTests(unittest.TestCase):
    def test_unsafe_targets_are_rejected_before_engine_creation(self):
        unsafe = (
            "", "    ", "sqlite://", BASE.replace("+psycopg", "+psycopg2"),
            BASE.replace("127.0.0.1", "localhost"), BASE.replace("127.0.0.1", "db.example.invalid"),
            BASE.replace("127.0.0.1", "127.0.0.1,127.0.0.2"),
            BASE.replace(":55432", ":55433"), BASE.replace(":55432", ""),
            BASE.replace(DATABASE, "solace_postgres_test_another"),
            BASE.replace(DATABASE, "solace_rehearsal"), BASE.replace(DATABASE, "solace_local"),
            BASE.replace(ROLE, "postgres"), BASE.replace(f":{PASSWORD}", ""),
            BASE + "?hostaddr=192.0.2.1", BASE + "?host=other", BASE + "?service=redirect",
            BASE + "?options=redirect", BASE.replace(":55432", ":bad"),
        )
        for index, url in enumerate(unsafe):
            with self.subTest(case=index):
                self.assert_rejected({**APPROVED, "SOLACE_TEST_DATABASE_URL": url})

    def test_missing_explicit_values_and_inherited_settings_fail_closed(self):
        for absent in APPROVED:
            environment = {key: value for key, value in APPROVED.items() if key != absent}
            self.assert_rejected({**environment, "DATABASE_URL": BASE})
        for settings in (
            {"SOLACE_ENV": "production"}, {"SOLACE_PRODUCTION": "1"},
            {"PGHOSTADDR": "192.0.2.1"}, {"PGSERVICE": "redirect"}, {"pgoptions": "redirect"},
            {"SOLACE_TEST_PORT": "5432", "SOLACE_TEST_DATABASE_URL": BASE.replace(":55432", ":5432")},
            {"SOLACE_TEST_DATABASE": "solace_rehearsal",
             "SOLACE_TEST_DATABASE_URL": BASE.replace(DATABASE, "solace_rehearsal")},
            {"SOLACE_TEST_DATABASE": "solace_local",
             "SOLACE_TEST_DATABASE_URL": BASE.replace(DATABASE, "solace_local")},
        ):
            self.assert_rejected({**APPROVED, **settings})

    def assert_rejected(self, environment):
        with patch("sqlalchemy.engine_from_config") as create, patch.object(Engine, "connect") as connect:
            with self.assertRaises(TestTargetError) as caught:
                create_live_test_app(environment)
            create.assert_not_called()
            connect.assert_not_called()
        self.assertNotIn(PASSWORD, str(caught.exception))
        supplied = environment.get("SOLACE_TEST_DATABASE_URL", "")
        if supplied.strip():
            self.assertNotIn(supplied, str(caught.exception))
        self.assertTrue(caught.exception.__cause__ is None)

    def test_approved_target_ignores_application_url(self):
        url = validate_test_url({**APPROVED, "DATABASE_URL": "irrelevant"})
        self.assertEqual((url.host, url.port, url.database, url.username), ("127.0.0.1", 55432, DATABASE, ROLE))


class TargetPreflightTests(unittest.TestCase):
    baseline = (DATABASE, "127.0.0.1", 55432, ROLE, ROLE, 180004, False, False, False, False, False)

    def connection(self, facts, versions):
        connection = Mock()
        rows = connection.execute.return_value
        rows.one.return_value = facts
        rows.scalars.return_value.all.return_value = versions
        return connection

    def test_read_only_preflight_accepts_only_matching_runtime_identity(self):
        url = validate_test_url(APPROVED)
        connection = self.connection(self.baseline, ["0002_auth_attempt_buckets"])
        verify_test_connection(connection, url)
        self.assertEqual(connection.method_calls[0].args, ("SET TRANSACTION READ ONLY",))
        self.assertEqual(connection.execute.call_count, 2)

        for index, replacement in enumerate((
            "other", "192.0.2.1", 5432, "postgres", "postgres", 170004, True, True, True, True, True,
        )):
            with self.subTest(field=index):
                facts = list(self.baseline)
                facts[index] = replacement
                connection = self.connection(tuple(facts), ["0002_auth_attempt_buckets"])
                with self.assertRaises(TestTargetError):
                    verify_test_connection(connection, url)
                self.assertEqual(connection.execute.call_count, 1)

    def test_missing_or_wrong_revision_is_rejected(self):
        for versions in ([], ["other"], ["0001_active_schema", "other"]):
            with self.assertRaises(TestTargetError):
                verify_test_connection(self.connection(self.baseline, versions), validate_test_url(APPROVED))


class FactoryImportTests(unittest.TestCase):
    def test_import_factory_and_live_module_without_creating_engine(self):
        code = """
from unittest.mock import patch
from sqlalchemy.engine import Engine
with patch('sqlalchemy.engine_from_config') as create, patch.object(Engine, 'connect') as connect:
    import app_factory
    import test_postgres_integration
    assert 'app' not in __import__('sys').modules
    assert callable(app_factory.create_app)
    assert test_postgres_integration.load_tests(None, None, None).countTestCases() == 0
    create.assert_not_called()
    connect.assert_not_called()
"""
        result = subprocess.run([sys.executable, "-B", "-c", code],
                                cwd=Path(__file__).resolve().parent, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def test_wsgi_entrypoint_and_cli_load_without_a_connection(self):
        code = """
from unittest.mock import patch
from sqlalchemy.engine import Engine
with patch('app_factory.database_config', return_value={
    'SQLALCHEMY_DATABASE_URI': 'sqlite://', 'SECRET_KEY': 'synthetic',
}), patch.object(Engine, 'connect') as connect:
    import app
    assert app.app.view_functions['create_appointment']
    assert 'db' in app.app.cli.commands and 'create-admin' in app.app.cli.commands
    connect.assert_not_called()
"""
        result = subprocess.run([sys.executable, "-B", "-c", code],
                                cwd=Path(__file__).resolve().parent, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
