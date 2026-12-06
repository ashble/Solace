"""Offline checks for the dedicated live limiter harness."""

import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from flask import Response
import test_postgres_auth_limits_live as live
from postgres_test_target import TestTargetError
from sqlalchemy.exc import TimeoutError as PoolTimeout


class LimiterHarnessSafetyTests(unittest.TestCase):
    def setUp(self):
        self.target = {
            live.OPT_IN: "1",
            live.EXCLUSIVE: "1",
            "SOLACE_TEST_DATABASE_URL": (
                f"postgresql+psycopg://{live.RUNTIME}:synthetic"
                f"@{live.HOST}:{live.PORT}/{live.DATABASE}"
            ),
            "SOLACE_TEST_DATABASE": live.DATABASE,
            "SOLACE_TEST_ROLE": live.RUNTIME,
            "SOLACE_TEST_PORT": str(live.PORT),
        }

    def test_only_approved_target_passes_offline_validation(self):
        url = live.approved_target(self.target)
        self.assertEqual((url.host, url.port, url.database, url.username),
                         (live.HOST, live.PORT, live.DATABASE, live.RUNTIME))
        for variable, value in (
            (live.OPT_IN, ""),
            (live.EXCLUSIVE, ""),
            ("PGHOST", ""),
            ("DATABASE_URL", ""),
            ("SOLACE_ENV", "production"),
            ("SOLACE_PRODUCTION", "1"),
        ):
            with self.subTest(variable=variable), self.assertRaises(TestTargetError):
                live.approved_target({**self.target, variable: value})
        for variable, old, new in (
            ("SOLACE_TEST_PORT", "55433", "55432"),
            ("SOLACE_TEST_DATABASE", live.DATABASE, "solace_postgres_test_run1"),
            ("SOLACE_TEST_ROLE", live.RUNTIME, live.OWNER),
            (None, live.HOST, "localhost"),
        ):
            with self.subTest(variable=variable):
                alternative = dict(self.target)
                if variable:
                    alternative[variable] = new
                alternative["SOLACE_TEST_DATABASE_URL"] = alternative["SOLACE_TEST_DATABASE_URL"].replace(old, new)
                with self.assertRaises(TestTargetError):
                    live.approved_target(alternative)

    def test_listener_requires_exact_pid_and_loopback(self):
        config = f"1234\n{live.DATA}\n5678\n55433\n"
        with patch.object(live.Path, "read_text", side_effect=["18", config] * 3), \
                patch.object(live.Path, "resolve", lambda path: path), \
                patch.object(live.subprocess, "run", side_effect=[
                    SimpleNamespace(stdout=" TCP 127.0.0.1:55433 0.0.0.0:0 LISTENING 1234"),
                    SimpleNamespace(stdout=str(live.BIN / "postgres.exe")),
                    SimpleNamespace(stdout=f"Database system identifier: {live.SYSTEM_ID}"),
                    SimpleNamespace(stdout=" TCP 0.0.0.0:55433 0.0.0.0:0 LISTENING 1234"),
                    SimpleNamespace(stdout=" TCP 127.0.0.1:55433 0.0.0.0:0 LISTENING 1235"),
                ]):
            self.assertEqual(live.local_server_epoch(), 5678)
            for _ in range(2):
                with self.assertRaises(TestTargetError):
                    live.local_server_epoch()

    def test_mismatched_listener_prevents_engine_creation(self):
        with patch.object(live, "local_server_epoch", return_value=123), \
                patch.object(live, "create_live_test_app") as create:
            with self.assertRaises(TestTargetError):
                live.build_app(self.target, "synthetic-signing-key", 124, "synthetic-tag")
        create.assert_not_called()

    def test_live_cases_are_excluded_from_unittest_discovery(self):
        self.assertEqual(live.load_tests(None, None, None).countTestCases(), 0)

    def test_cleanup_refuses_changed_preserved_rows_and_unclaimed_rows(self):
        for rows in ({**live.PRESERVED, -2: (5986420, 3)}, {**live.PRESERVED, 91: (5986420, 1)}):
            with self.subTest(keys=sorted(rows)):
                self.assert_cleanup_refused({}, {key: (*value, "100", "(0,1)") for key, value in rows.items()})

    def test_cleanup_refuses_same_key_change_and_replaced_row(self):
        expected = {90: (5986420, 1, "100", "(0,1)")}
        for actual in ((5986420, 2, "100", "(0,1)"), (5986420, 1, "101", "(0,2)")):
            with self.subTest(actual=actual):
                self.assert_cleanup_refused(expected, {**self.preserved_rows(), 90: actual})

    def test_cleanup_preserves_unexpected_row_under_claimed_key(self):
        self.assert_cleanup_refused({}, {**self.preserved_rows(), 90: (5986420, 1, "100", "(0,1)")})

    def preserved_rows(self):
        return {key: (*value, "99", "(0,1)") for key, value in live.PRESERVED.items()}

    def cleanup_case(self):
        case = live.PostgresLimiterVerification()
        case.epoch = 123
        case.owned = {live.GLOBAL, 90}
        case.worker_launches = []
        return case

    def assert_cleanup_refused(self, expected, rows):
        case = self.cleanup_case()
        case.expected_rows = expected
        with patch.object(live, "local_server_epoch", return_value=123), \
                patch.object(live, "verify_identity"), patch.object(case, "require_exclusive"), \
                patch.object(case, "owner", create=True) as owner:
            owner.execute.side_effect = [Mock(), Mock(), [(key, *row) for key, row in rows.items()]]
            with self.assertRaises(TestTargetError):
                case.cleanup_fixtures()
            owner.transaction.return_value.__enter__.assert_called_once()
            owner.transaction.return_value.__exit__.assert_called_once()
            self.assertEqual(owner.execute.call_args_list[1], call(
                "LOCK TABLE public.auth_attempt_buckets IN SHARE ROW EXCLUSIVE MODE"))
            self.assertTrue(all("DELETE" not in item.args[0] for item in owner.execute.call_args_list))

    def test_worker_surviving_termination_blocks_fixture_cleanup(self):
        case = self.cleanup_case()
        worker = Mock(pid=9797, exitcode=None)
        worker.is_alive.return_value = True
        case.worker_launches.append(live.WorkerLaunch(worker, started=True))
        with self.assertRaisesRegex(TestTargetError, r"9797.*\[-1, 90\]"):
            case.stop_workers()
        worker.terminate.assert_called_once()
        worker.kill.assert_called_once()
        worker.close.assert_not_called()
        with patch.object(case, "owner", create=True) as owner, self.assertRaisesRegex(TestTargetError, "9797"):
            case.cleanup_fixtures()
        owner.transaction.assert_not_called()

    def test_interrupted_worker_launch_preserves_fixture_keys(self):
        case = self.cleanup_case()
        case.target = {}
        case.signing_key = "test-key"
        case.tag = "test-tag"
        worker = Mock(pid=None, exitcode=None)

        def interrupted():
            self.assertIs(case.worker_launches[0].process, worker)
            self.assertFalse(case.worker_launches[0].started)
            raise KeyboardInterrupt

        worker.start.side_effect = interrupted
        with patch.object(live.multiprocessing, "get_context") as context:
            context.return_value.Process.return_value = worker
            with self.assertRaisesRegex(TestTargetError, r"1 unknown PID.*\[-1, 90\]"):
                case.process_race(("192.0.2.1", "192.0.2.2"))
        worker.close.assert_not_called()
        self.assertEqual(case.owned, {-1, 90})
        with patch.object(case, "owner", create=True) as owner, self.assertRaises(TestTargetError):
            case.cleanup_fixtures()
        owner.transaction.assert_not_called()

    def test_response_leak_failures_never_print_markers(self):
        case = self.cleanup_case()
        credentials = ("offline-owner-secret", "offline-runtime-secret", "offline-signing-secret",
                       "postgresql+psycopg://example.invalid/offline-secret-url")
        submitted = (live.PROBE_EMAIL, "offline-submitted-csrf", "offline-session-cookie")
        case.protected_values = credentials
        for marker in (*submitted, *credentials, live.HOST, live.DATABASE, live.OWNER, live.RUNTIME):
            for location in ("body", "header"):
                with self.subTest(location=location):
                    response = Response("temporarily unavailable", status=503,
                                        headers={"Cache-Control": "no-store"})
                    if location == "body":
                        response.set_data("temporarily unavailable " + marker)
                    else:
                        response.headers["X-Synthetic-Leak"] = marker
                    self.assert_safe_response_failure(case, response, submitted, marker)

    def test_failed_response_contract_assertions_do_not_dump_body_or_headers(self):
        case = self.cleanup_case()
        case.protected_values = ()
        for body, headers in (
            ("offline-session-cookie", {"Cache-Control": "no-store"}),
            ("temporarily unavailable", {"Cache-Control": "offline-session-cookie"}),
            ("temporarily unavailable", {"Cache-Control": "no-store",
                                         "Retry-After": "1", "X-Synthetic-Leak": "offline-session-cookie"}),
        ):
            response = Response(body, status=503, headers=headers)
            self.assert_safe_response_failure(case, response, ("offline-session-cookie",), "offline-session-cookie")

    def assert_safe_response_failure(self, case, response, submitted, marker):
        output = io.StringIO()
        test = unittest.FunctionTestCase(lambda: case.check_response((response, 0, False, submitted), 503))
        result = unittest.TextTestRunner(stream=output).run(test)
        self.assertEqual(len(result.failures), 1)
        self.assertTrue(marker not in output.getvalue(), "Assertion output contained a protected marker.")

    def test_connected_identity_mismatch_invalidates_connection(self):
        wrong = (live.DATABASE, live.RUNTIME, live.RUNTIME, live.HOST, live.PORT,
                 "180004", "different_cluster", 123)
        connection = Mock()
        connection.exec_driver_sql.return_value.one.return_value = wrong
        with self.assertRaises(TestTargetError):
            live.guard_connection(connection, 123, "test-tag")
        connection.invalidate.assert_called_once()
        connection.commit.assert_not_called()

    def test_unverifiable_new_connection_is_rejected_by_checkout_hook(self):
        with patch.object(live, "local_server_epoch", return_value=123), \
                patch.object(live, "create_live_test_app") as create, patch.object(live.event, "listen") as listen:
            app, engine = Mock(config={}), Mock()
            engine.connect.return_value = patch.dict({})
            create.return_value = app, engine
            live.build_app(self.target, "test-key", 123, "test-tag")
            self.assertEqual(listen.call_args.args[:2], (engine, "engine_connect"))
            callback = listen.call_args.args[2]
        connection = Mock()
        connection.exec_driver_sql.side_effect = OSError("synthetic connection error")
        with self.assertRaises(TestTargetError):
            callback(connection)
        connection.invalidate.assert_called_once()
        connection.commit.assert_not_called()

    def test_pool_checkout_requires_the_expected_error_and_elapsed_time(self):
        live.require_checkout_timeout([PoolTimeout()], 5.1, 5)
        for errors, elapsed in (([RuntimeError()], 5.1), ([], 5.1), ([PoolTimeout()], 0.1)):
            with self.subTest(elapsed=elapsed), self.assertRaises(AssertionError):
                live.require_checkout_timeout(errors, elapsed, 5)
