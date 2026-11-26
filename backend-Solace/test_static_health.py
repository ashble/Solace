import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from app_factory import create_app
from config import database_config
from extensions import db


TEST_CONFIG = {
    "TESTING": True,
    "SECRET_KEY": "synthetic-test-secret",
    "SQLALCHEMY_DATABASE_URI": "sqlite://",
}
REVISION = "0002_auth_attempt_buckets"


class StaticAssetTests(unittest.TestCase):
    def test_required_directories_are_accepted(self):
        app = create_app(TEST_CONFIG)
        self.assertEqual(Path(app.static_folder).name, "static")
        self.assertEqual(Path(app.static_folder).parent.name, "frontend-Solace")
        self.assertEqual(Path(app.template_folder).parent, Path(app.static_folder).parent)

    def test_missing_frontend_directory_fails_without_initializing_database(self):
        for missing in ("static", "templates"):
            with self.subTest(directory=missing), tempfile.TemporaryDirectory() as workspace:
                root = Path(workspace)
                (root / ("templates" if missing == "static" else "static")).mkdir()
                with patch("app_factory.FRONTEND_DIR", root), patch.object(db, "init_app") as initialize:
                    with self.assertRaisesRegex(RuntimeError, f"frontend-Solace/{missing}"):
                        create_app(TEST_CONFIG)
                    initialize.assert_not_called()

    def test_assets_and_compatibility_routes_remain_available(self):
        client = create_app(TEST_CONFIG).test_client()
        for canonical, legacy in (
            ("/static/css/styles.css", "/styles.css"),
            ("/static/js/sean-pages.js", "/sean-pages.js"),
            ("/static/solace-logo-pnjee.png", "/solace-logo-pnjee.png"),
        ):
            with self.subTest(asset=canonical), client.get(canonical) as asset, client.get(legacy) as alias:
                self.assertEqual(asset.status_code, 200)
                self.assertEqual(alias.status_code, 200)
                self.assertTrue(asset.data)
                self.assertEqual(asset.data, alias.data)

    def test_backend_files_are_not_served(self):
        client = create_app(TEST_CONFIG).test_client()
        for path in (
            "/static/app.py", "/static/solace.db", "/static/solace.db.backup",
            "/static/%2e%2e/backend-Solace/app.py",
            "/static/%2e%2e/%2e%2e/backend-Solace/solace.db",
            "/static/%2e%2e/%2e%2e/solace.db.backup",
        ):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 404)


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TEST_CONFIG)
        self.client = self.app.test_client()
        with self.app.app_context():
            self.engine = db.engine
        self.addCleanup(self.engine.dispose)

    def seed_revisions(self, *revisions):
        with self.engine.begin() as connection:
            connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
            for revision in revisions:
                connection.execute(text("INSERT INTO alembic_version VALUES (:revision)"), {"revision": revision})

    def assert_not_ready(self, response):
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json, {"status": "not ready"})
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_liveness_does_not_connect(self):
        with patch.object(self.engine, "connect", side_effect=AssertionError("Unexpected connection")) as connect:
            response = self.client.get("/health/live")
        connect.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ok"})

    def test_readiness_accepts_expected_revision(self):
        self.seed_revisions(REVISION)
        response = self.client.get("/health/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ready"})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(inspect(self.engine).get_table_names(), ["alembic_version"])

    def test_readiness_rejects_unavailable_database_without_exposing_details(self):
        error = OperationalError("SELECT internal_info", {}, RuntimeError("synthetic-sensitive-detail"))
        with patch.object(self.engine, "connect", side_effect=error):
            response = self.client.get("/health/ready")
        self.assert_not_ready(response)
        self.assertNotIn(b"internal_info", response.data)
        self.assertNotIn(b"synthetic-sensitive-detail", response.data)

    def test_readiness_rejects_missing_version_table_without_initializing_schema(self):
        self.assert_not_ready(self.client.get("/health/ready"))
        self.assertEqual(inspect(self.engine).get_table_names(), [])

    def test_readiness_rejects_empty_wrong_or_additional_revisions(self):
        for revisions in ((), ("wrong",), (REVISION, "unexpected")):
            with self.subTest(revisions=revisions):
                if not inspect(self.engine).has_table("alembic_version"):
                    self.seed_revisions()
                with self.engine.begin() as connection:
                    connection.execute(text("DELETE FROM alembic_version"))
                    for revision in revisions:
                        connection.execute(text("INSERT INTO alembic_version VALUES (:value)"), {"value": revision})
                self.assert_not_ready(self.client.get("/health/ready"))

    def test_postgresql_readiness_applies_transaction_limits_and_releases_connection(self):
        with patch.object(self.engine, "connect") as connect, patch("database.MigrationContext") as migration:
            manager = connect.return_value
            connection = manager.__enter__.return_value
            connection.dialect.name = "postgresql"
            migration.configure.return_value.get_current_heads.return_value = (REVISION,)
            self.assertEqual(self.client.get("/health/ready").status_code, 200)
            connection.exec_driver_sql.assert_any_call("SET TRANSACTION READ ONLY")
            connection.exec_driver_sql.assert_any_call("SET LOCAL statement_timeout = '2s'")
            manager.__exit__.assert_called_once_with(None, None, None)


class ConnectionTimeoutTests(unittest.TestCase):
    def test_unbounded_or_invalid_connect_timeout_is_rejected(self):
        for timeout in ("0", "-1", "31", "example"):
            with self.subTest(timeout=timeout), patch.dict("os.environ", {
                "DATABASE_URL": f"postgresql+psycopg://localhost/solace_local?connect_timeout={timeout}",
            }, clear=True):
                with self.assertRaisesRegex(RuntimeError, "connect_timeout"):
                    database_config()
