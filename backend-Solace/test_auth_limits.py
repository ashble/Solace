import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from ipaddress import ip_address
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, call, patch

from sqlalchemy import event, select
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError, TimeoutError

from app_factory import create_app
from auth_limits import AuthAttemptBucket, request_source
from extensions import db


class AuthLimitsTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "synthetic-auth-limit-key",
            "SQLALCHEMY_DATABASE_URI": URL.create("sqlite", database=str(Path(workspace.name, "fixture.db"))),
        })
        with self.app.app_context():
            engine = db.engine
            self.addCleanup(engine.dispose)
            db.metadata.create_all(engine)

    def submit(self, path, address="192.0.2.10", forwarded=None, csrf=True):
        with self.app.test_client() as browser:
            with browser.session_transaction() as session:
                session["csrf_token"] = "synthetic-csrf"
            headers = {"X-CSRF-Token": "synthetic-csrf"} if csrf else {}
            if forwarded is not None:
                headers["X-Forwarded-For"] = forwarded
            return browser.post(path, headers=headers, environ_overrides={"REMOTE_ADDR": address})

    @patch("auth_limits.time", return_value=601)
    def test_form_limits_ignore_spoofing_and_expire(self, clock):
        self.assertEqual(self.submit("/register", csrf=False).status_code, 403)
        for path, limit, normal_status in (("/login", 15, 401), ("/register", 8, 400)):
            with self.subTest(path=path):
                for attempt in range(limit):
                    result = self.submit(path, forwarded=f"203.0.113.{attempt + 1}")
                    self.assertEqual(result.status_code, normal_status)
                limited = self.submit(path)
                self.assertEqual((limited.status_code, limited.headers["Retry-After"]), (429, "299"))
                self.assertIn(b"Too many attempts", limited.data)
                self.assertEqual(limited.headers["Cache-Control"], "no-store")
        with patch("auth_limits.time", return_value=900):
            self.assertEqual(self.submit("/login").status_code, 401)
            self.assertEqual(self.submit("/register").status_code, 400)
        with self.app.app_context():
            buckets = db.session.scalars(select(AuthAttemptBucket)).all()
            self.assertEqual(len(buckets), 4)
            self.assertTrue(all(bucket.window_id == 3 and bucket.attempts == 1 for bucket in buckets))

    def test_trusted_immediate_peer_uses_only_rightmost_hop(self):
        self.app.config["AUTH_TRUSTED_PROXIES"] = {ip_address("192.0.2.10")}
        for peer, header, expected in (
            ("192.0.2.10", "203.0.113.9, 198.51.100.2", "198.51.100.2"),
            ("192.0.2.10", "203.0.113.9, malformed", "192.0.2.10"),
            ("192.0.2.11", "198.51.100.2", "192.0.2.11"),
            ("192.0.2.10", "2001:db8::123", "2001:db8::/64"),
        ):
            with self.subTest(peer=peer, header=header), self.app.test_request_context(
                headers={"X-Forwarded-For": header}, environ_overrides={"REMOTE_ADDR": peer},
            ):
                self.assertEqual(request_source(), expected)

    def test_postgres_settings_precede_clock_and_reservations_in_same_transaction(self):
        with patch("auth_limits.db") as limiter_db:
            checkout = limiter_db.engine.connect.return_value
            connection = checkout.__enter__.return_value
            connection.dialect.name = "postgresql"
            connection.scalar.side_effect = [601, 2, 2]

            self.assertEqual(self.submit("/login").status_code, 401)

            connection.assert_has_calls([
                call.begin(),
                call.begin().__enter__(),
                call.exec_driver_sql("SET LOCAL statement_timeout = '2s'"),
                call.exec_driver_sql("SET LOCAL lock_timeout = '1s'"),
                call.scalar(ANY),
                call.scalar(ANY, {"bucket": ANY, "window": 2, "limit": 15}),
                call.scalar(ANY, {"bucket": -1, "window": 2, "limit": 300}),
                call.begin().__exit__(None, None, None),
            ])
            clock = connection.scalar.call_args_list[0].args[0]
            self.assertIn("clock_timestamp()", str(clock))
            self.assertEqual(connection.scalar.call_count, 3)
            connection.execute.assert_not_called()
            checkout.__exit__.assert_called_once_with(None, None, None)

    def test_postgres_denial_uses_rejecting_bucket_and_fresh_clock(self):
        cases = (
            ("source rounds up", [601, None], 2, "601.25", "299"),
            ("source near expiry", [601, None], 2, "899.99", "1"),
            ("source expired during denial", [899, None], 2, "900.01", "1"),
            ("source advanced during contention", [899, None], 3, "900.01", "300"),
            ("global near expiry", [601, 2, None], 2, "898.95", "2"),
            ("global advanced during contention", [899, 2, None], 3, "901.25", "299"),
        )
        for label, scalars, denied_window, denied_at, expected in cases:
            with self.subTest(label=label), patch("auth_limits.db") as limiter_db:
                connection = limiter_db.engine.connect.return_value.__enter__.return_value
                connection.dialect.name = "postgresql"
                connection.scalar.side_effect = scalars
                connection.execute.return_value.one.return_value = (denied_window, Decimal(denied_at))

                response = self.submit("/login")

                self.assertEqual((response.status_code, response.headers["Retry-After"]), (429, expected))
                self.assertEqual(connection.scalar.call_count, len(scalars))
                connection.execute.assert_called_once()
                rejecting_bucket = connection.scalar.call_args.args[1]["bucket"]
                query = connection.execute.call_args.args[0].compile()
                self.assertIn("clock_timestamp()", str(query))
                self.assertEqual(query.params, {"bucket_1": rejecting_bucket})
                connection.assert_has_calls([
                    call.execute(ANY), call.execute().one(), call.begin().__enter__().rollback(),
                ])

    def test_postgres_failure_reading_fresh_clock_is_unavailable(self):
        failure = DBAPIError("private SQL", {}, SimpleNamespace(sqlstate="57014"))
        with patch("auth_limits.db") as limiter_db, self.assertLogs(self.app.logger, level="WARNING"):
            checkout = limiter_db.engine.connect.return_value
            connection = checkout.__enter__.return_value
            connection.dialect.name = "postgresql"
            connection.scalar.side_effect = [899, 2, None]
            connection.execute.side_effect = failure

            self.assert_unavailable(self.submit("/register"))

            self.assertEqual(connection.scalar.call_count, 3)
            connection.begin.return_value.__exit__.assert_called_once_with(DBAPIError, failure, ANY)
            checkout.__exit__.assert_called_once_with(DBAPIError, failure, ANY)

    @patch.dict("auth_limits.POLICIES", {"register": (1, 4, 1)})
    def test_global_denial_reads_fresh_time_and_rolls_back_other_source(self):
        with patch("auth_limits.time", return_value=601):
            self.assertEqual(self.submit("/register").status_code, 400)
        with patch("auth_limits.time", side_effect=[602, 899.5]):
            denied = self.submit("/register", address="192.0.2.11")
        self.assertEqual((denied.status_code, denied.headers["Retry-After"]), (429, "1"))
        with self.app.app_context():
            buckets = db.session.scalars(select(AuthAttemptBucket)).all()
            self.assertEqual(sorted(bucket.attempts for bucket in buckets), [1, 1])

    def test_postgres_timeout_stops_both_routes_and_releases_contexts(self):
        for path, state in (("/login", "57014"), ("/register", "55P03")):
            failure = DBAPIError("private SQL", {}, SimpleNamespace(sqlstate=state))
            with self.subTest(path=path), patch("auth_limits.db") as limiter_db, \
                    patch("routes.auth_routes.select") as lookup, \
                    patch("routes.auth_routes.validate_account") as validate, \
                    patch("routes.auth_routes.create_account") as create, \
                    self.assertLogs(self.app.logger, level="WARNING") as logs:
                checkout = limiter_db.engine.connect.return_value
                connection = checkout.__enter__.return_value
                connection.dialect.name = "postgresql"
                connection.scalar.side_effect = [601, 2, failure]

                response = self.submit(path)

                self.assert_unavailable(response)
                self.assertNotIn("private SQL", "\n".join(logs.output))
                self.assertEqual(connection.scalar.call_count, 3)
                connection.begin.return_value.__exit__.assert_called_once_with(DBAPIError, failure, ANY)
                checkout.__exit__.assert_called_once_with(DBAPIError, failure, ANY)
                lookup.assert_not_called()
                validate.assert_not_called()
                create.assert_not_called()

    def test_pool_checkout_timeout_is_sanitized(self):
        with patch("auth_limits.db") as limiter_db, self.assertLogs(self.app.logger, level="WARNING") as logs:
            limiter_db.engine.connect.side_effect = TimeoutError("private database host")
            self.assert_unavailable(self.submit("/login"))
            self.assertNotIn("private database host", "\n".join(logs.output))

    def assert_unavailable(self, response):
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"temporarily unavailable", response.data)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn("Retry-After", response.headers)
        for marker in (b"private SQL", b"private database host", b"Traceback"):
            self.assertNotIn(marker, response.data)

    def test_unexpected_database_programming_error_is_distinct(self):
        error = ProgrammingError("private SQL", {}, SimpleNamespace(sqlstate="42601"))
        with patch("auth_limits.db") as limiter_db, self.assertLogs(self.app.logger, level="ERROR") as logs:
            limiter_db.engine.connect.side_effect = error
            response = self.submit("/register")
        self.assertEqual(response.status_code, 500)
        self.assertIn("failed unexpectedly", "\n".join(logs.output))
        self.assertNotIn("private SQL", "\n".join(logs.output))
        self.assertNotIn(b"private SQL", response.data)

    def test_failed_global_reservation_rolls_back_source_and_next_request_recovers(self):
        with self.app.app_context():
            engine = db.engine
        failed_global = MagicMock(side_effect=OperationalError("private SQL", {}, RuntimeError()))

        def interrupt_global(_connection, _cursor, statement, parameters, _context, _executemany):
            if "INSERT INTO auth_attempt_buckets" in statement and parameters[0] == -2:
                failed_global()

        event.listen(engine, "before_cursor_execute", interrupt_global)
        try:
            with self.assertLogs(self.app.logger, level="WARNING"):
                self.assert_unavailable(self.submit("/register"))
        finally:
            event.remove(engine, "before_cursor_execute", interrupt_global)
        failed_global.assert_called_once_with()
        with self.app.app_context():
            self.assertEqual(db.session.scalars(select(AuthAttemptBucket)).all(), [])
        self.assertEqual(self.submit("/register").status_code, 400)
        with self.app.app_context():
            buckets = db.session.scalars(select(AuthAttemptBucket)).all()
            self.assertEqual(sorted(bucket.attempts for bucket in buckets), [1, 1])

    @patch("auth_limits.time", return_value=601)
    @patch.dict("auth_limits.POLICIES", {"register": (1, 4, 2)})
    def test_concurrent_requests_share_global_budget_and_denials_rollback(self, _clock):
        barrier = Barrier(4, timeout=10)

        def submit(address):
            barrier.wait()
            return self.submit("/register", address).status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(submit, (f"192.0.2.{i}" for i in range(1, 5))))
        self.assertCountEqual(statuses, [400, 400, 429, 429])
        with self.app.app_context():
            buckets = db.session.scalars(select(AuthAttemptBucket)).all()
            self.assertEqual(sum(bucket.attempts for bucket in buckets if bucket.bucket >= 0), 2)
            self.assertEqual(db.session.get(AuthAttemptBucket, -2).attempts, 2)
