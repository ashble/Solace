"""Use the private Invoke-SolacePhase3D2LiveHarness.ps1 launcher.

Use the four SOLACE_TEST_* target settings required by postgres_test_target,
plus SOLACE_TEST_OWNER_PASSWORD, SOLACE_TEST_LIVE_LIMITER=1, and
SOLACE_TEST_EXCLUSIVE_LIMITER=1. Before opting in, stop other clients and
prevent them from reconnecting for the entire run, including cleanup.
Session checks and the advisory lock cannot prevent later connections.
Do not run this harness if exclusive use cannot be established.
The owner
password is consumed from the parent process environment before workers spawn.
This file does not start, stop, migrate, or provision PostgreSQL.
"""

import hashlib
import hmac
import io
import json
import math
import multiprocessing
import os
import re
import secrets
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from queue import Empty
from threading import Barrier, Event
from unittest.mock import patch

if __name__ == "__main__":
    # The launcher releases stdin only after placing this process in its Windows job.
    if sys.stdin.isatty() or sys.stdin.readline(64).strip() != "SOLACE_PHASE3D2_JOB_READY":
        sys.exit("The supervised Solace launcher is required.")

import psycopg
from sqlalchemy import event
from sqlalchemy.exc import TimeoutError as PoolTimeout

from auth_limits import POLICIES, SOURCE_BUCKETS, WINDOW_SECONDS
from postgres_test_target import TestTargetError, create_live_test_app, validate_test_url
from routes import auth_routes


DATABASE = "solace_postgres_test_phase3d_run2"
RUNTIME = "solace_pgtest_runtime_phase3d_run2"
OWNER = "solace_pgtest_owner_phase3d_run2"
HOST, PORT = "127.0.0.1", 55433
DATA = Path(r"C:\Users\Sean Jozef M Vibar\AppData\Local\Solace-PgTest\phase3d-run2\data")
CLUSTER = "solace_phase3d_run2"
SYSTEM_ID = "7712332564873675204"
BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
SYSTEM = Path(r"C:\Windows\System32")
CREDENTIAL_CHECKER = DATA.parents[2] / "SolacePhase3D2" / "Test-SolacePhase3D2Credentials.ps1"
PRESERVED = {-2: (5986420, 2), 92822: (5986420, 2)}
GLOBAL = -1
LOGIN = (0, 15, 300)
OPT_IN = "SOLACE_TEST_LIVE_LIMITER"
EXCLUSIVE = "SOLACE_TEST_EXCLUSIVE_LIMITER"
OWNER_PASSWORD = "SOLACE_TEST_OWNER_PASSWORD"
TARGET_NAMES = ("SOLACE_TEST_DATABASE_URL", "SOLACE_TEST_DATABASE", "SOLACE_TEST_ROLE", "SOLACE_TEST_PORT")
PROBE_EMAIL = "limiter-probe@example.invalid"
APPROVED_HBA = (
    ("local", "all", "all", "scram-sha-256"),
    ("host", "all", "all", "127.0.0.1/32", "scram-sha-256"),
    ("host", "all", "all", "::1/128", "scram-sha-256"),
    ("local", "replication", "all", "scram-sha-256"),
    ("host", "replication", "all", "127.0.0.1/32", "scram-sha-256"),
    ("host", "replication", "all", "::1/128", "scram-sha-256"),
)


@dataclass(eq=False)
class WorkerLaunch:
    process: object
    started: bool = False
    pid: int | None = None


def load_tests(loader, tests, pattern):
    return unittest.TestSuite()


def approved_target(environment):
    if environment.get(OPT_IN) != "1":
        raise TestTargetError("Explicit live limiter opt-in is required.")
    if environment.get(EXCLUSIVE) != "1":
        raise TestTargetError("Exclusive use of the disposable database must be confirmed.")
    if any(key.upper() == "DATABASE_URL" for key in environment):
        raise TestTargetError("Remove DATABASE_URL from the verification process.")
    url = validate_test_url(environment)
    if (url.host, url.port, url.database, url.username) != (HOST, PORT, DATABASE, RUNTIME):
        raise TestTargetError("The target is not the approved limiter test instance.")
    return url


def verify_credential_authorization(owner_password, runtime_password):
    """Recheck both markers and match the actual credentials before database access."""
    failure = "Live credentials could not be authorized by the private recovery store."
    if os.name != "nt" or not owner_password or not runtime_password:
        raise TestTargetError(failure)
    try:
        result = subprocess.run(
            [str(SYSTEM / "WindowsPowerShell" / "v1.0" / "powershell.exe"),
             "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
             "-File", str(CREDENTIAL_CHECKER), "-AuthorizeHarness"],
            input=json.dumps({"owner": owner_password, "runtime": runtime_password}).encode("ascii"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            env={key: value for key, value in os.environ.items()
                 if key.upper() not in (OWNER_PASSWORD, "SOLACE_TEST_DATABASE_URL")},
        )
    except (OSError, subprocess.SubprocessError):
        raise TestTargetError(failure) from None
    if result.returncode != 0:
        raise TestTargetError(failure)


def local_server_epoch():
    """Tie the TCP listener to the approved cluster's postmaster before connecting."""
    try:
        if DATA.resolve() != DATA or (DATA / "PG_VERSION").read_text().strip() != "18":
            raise ValueError
        data = (DATA / "postmaster.pid").read_text().splitlines()
        pid, directory, started, port = data[:4]
        if Path(directory).resolve() != DATA or int(port) != PORT or int(pid) <= 0:
            raise ValueError
        def metadata(executable, *args):
            return subprocess.run([str(executable), *args], capture_output=True, text=True,
                                  timeout=8, check=True).stdout
        result = metadata(SYSTEM / "netstat.exe", "-ano")
        listeners = []
        for line in result.splitlines():
            match = re.fullmatch(r"\s*TCP\s+(\S+):55433\s+\S+\s+LISTENING\s+(\d+)\s*", line)
            if match:
                listeners.append(match.groups())
        if listeners != [(HOST, pid)]:
            raise ValueError
        image = metadata(SYSTEM / "WindowsPowerShell" / "v1.0" / "powershell.exe",
                         "-NoProfile", "-NonInteractive", "-Command",
                         f"(Get-Process -Id {int(pid)} -ErrorAction Stop).Path").strip()
        if Path(image).resolve() != BIN / "postgres.exe":
            raise ValueError
        control = metadata(BIN / "pg_controldata.exe", "-D", str(DATA))
        if not re.search(rf"(?m)^Database system identifier:\s+{SYSTEM_ID}\s*$", control):
            raise ValueError
        return int(started)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        raise TestTargetError("The approved local PID, directory, and listener could not be verified.") from None


def verify_authentication_configuration():
    try:
        for leaf in ("postgresql.conf", "postgresql.auto.conf"):
            config = DATA / leaf
            if config.resolve() != config:
                raise ValueError
            for line in config.read_text(encoding="ascii").splitlines():
                setting = line.strip()
                if not setting or setting.startswith("#"):
                    continue
                assignment = re.match(r"([a-zA-Z_][a-zA-Z_0-9]*)\s*=", setting)
                if not assignment or assignment[1].lower() in {
                    "include", "include_if_exists", "include_dir", "hba_file",
                    "config_file", "data_directory",
                }:
                    raise ValueError
        path = DATA / "pg_hba.conf"
        if path.resolve() != path:
            raise ValueError
        rules = tuple(tuple(rule.split()) for line in path.read_text(encoding="ascii").splitlines()
                      if (rule := line.partition("#")[0].strip()))
        if rules != APPROVED_HBA:
            raise ValueError
    except (OSError, ValueError):
        raise TestTargetError("The approved SCRAM authentication rules could not be established.") from None


IDENTITY = """SELECT current_database(), session_user, current_user,
                     host(inet_server_addr()), inet_server_port(),
                     current_setting('server_version_num'), current_setting('cluster_name'),
                     floor(extract(epoch FROM pg_postmaster_start_time()))::bigint"""


def verify_identity(row, role, epoch):
    if tuple(row) != (DATABASE, role, role, HOST, PORT, "180004", CLUSTER, epoch):
        raise TestTargetError("Connected PostgreSQL instance identity differs from the approved target.")


def guard_connection(connection, epoch, tag):
    """Verify each checkout before use, including newly opened physical connections."""
    try:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        verify_identity(connection.exec_driver_sql(IDENTITY).one(), RUNTIME, epoch)
        connection.exec_driver_sql("SELECT set_config('application_name', %s, false)", (tag,))
        connection.commit()
    except Exception:
        connection.invalidate()
        raise TestTargetError("Runtime connection identity could not be verified.") from None


def build_app(environment, signing_key, epoch, tag):
    approved_target(environment)
    if local_server_epoch() != epoch:
        raise TestTargetError("The approved listener changed.")
    app, engine = create_live_test_app(environment)
    try:
        event.listen(engine, "engine_connect", lambda connection: guard_connection(connection, epoch, tag))
        with engine.connect():
            pass  # Verify and tag the connection opened by the existing preflight.
        app.config["SECRET_KEY"] = signing_key
    except BaseException:
        engine.dispose()
        raise
    return app, engine


def source_key(signing_key, address):
    digest = hmac.digest(signing_key.encode(), address.encode("ascii"), hashlib.sha256)
    return int.from_bytes(digest[:2], "big")


def login(app, address):
    with app.test_client() as browser:
        if browser.get("/login").status_code != 200:
            raise AssertionError("Could not obtain a login form.")
        with browser.session_transaction() as session:
            csrf = session.get("csrf_token")
        if not csrf:
            raise AssertionError("Login form did not establish a CSRF token.")
        cookie_name = app.config["SESSION_COOKIE_NAME"]
        submitted_cookie = browser.get_cookie(cookie_name)
        started = time.monotonic()
        response = browser.post(
            "/login", data={"email": PROBE_EMAIL, "password": "", "csrf_token": csrf},
            environ_overrides={"REMOTE_ADDR": address},
        )
        elapsed = time.monotonic() - started
        with browser.session_transaction() as session:
            authenticated = "user_id" in session
    markers = (PROBE_EMAIL, csrf)
    if submitted_cookie is not None:
        markers += (submitted_cookie.value,)
    return response, elapsed, authenticated, markers


def process_worker(environment, signing_key, epoch, tag, gate, results, address):
    engine = None
    try:
        app, engine = build_app(environment, signing_key, epoch, tag)
        gate.wait(timeout=15)
        response, _, authenticated, _ = login(app, address)
        results.put((os.getpid(), address, response.status_code, authenticated))
    except BaseException as error:
        # Never send driver error text, request data, or credentials over IPC.
        results.put((os.getpid(), address, type(error).__name__, False))
    finally:
        if engine is not None:
            engine.dispose()


def reservations(statement, parameters):
    return isinstance(parameters, dict) and "INSERT INTO auth_attempt_buckets" in statement


def require_checkout_timeout(errors, elapsed, configured):
    if len(errors) != 1 or not isinstance(errors[0], PoolTimeout):
        raise AssertionError("Expected one SQLAlchemy pool checkout timeout.")
    if not max(0, configured - 0.1) <= elapsed <= configured + 3:
        raise AssertionError("Pool checkout elapsed time was outside the expected tolerance.")


class PostgresLimiterVerification(unittest.TestCase):
    __test__ = False  # pytest must not collect the explicit live runner.

    @classmethod
    def setUpClass(cls):
        environment = dict(os.environ)
        url = approved_target(environment)
        password = os.environ.pop(OWNER_PASSWORD, None)
        environment.pop(OWNER_PASSWORD, None)
        if not password:
            raise TestTargetError("The dedicated owner credential is required for fixtures.")
        verify_credential_authorization(password, url.password)
        cls.target = {key: environment[key] for key in (*TARGET_NAMES, OPT_IN, EXCLUSIVE)}
        cls.signing_key = secrets.token_hex(32)
        cls.tag = "solace-limiter-" + secrets.token_hex(16)
        cls.worker_launches = []
        cls.protected_values = (password, url.password, environment["SOLACE_TEST_DATABASE_URL"], cls.signing_key)
        verify_authentication_configuration()
        cls.epoch = local_server_epoch()
        connect = dict(host=HOST, port=PORT, dbname=DATABASE, connect_timeout=5, autocommit=True,
                       application_name=cls.tag, require_auth="scram-sha-256")
        cls.owner = psycopg.connect(
            **connect, user=OWNER, password=password,
            options="-c statement_timeout=5000 -c lock_timeout=2000",
        )
        cls.addClassCleanup(cls.owner.close)
        cls.observer = psycopg.connect(
            **connect, user=RUNTIME, password=url.password,
            options="-c default_transaction_read_only=on -c statement_timeout=4000",
        )
        cls.addClassCleanup(cls.observer.close)
        cls.verify_baseline()
        scope = cls.observer.execute(
            "SELECT has_database_privilege(current_database(),'CONNECT'),"
            " has_database_privilege(current_database(),'TEMP'),"
            " has_schema_privilege('public','USAGE'), has_schema_privilege('public','CREATE'),"
            " has_table_privilege('public.auth_attempt_buckets','SELECT'),"
            " has_table_privilege('public.auth_attempt_buckets','INSERT'),"
            " has_table_privilege('public.auth_attempt_buckets','UPDATE'),"
            " has_table_privilege('public.auth_attempt_buckets','DELETE'),"
            " pg_get_userbyid(datdba) FROM pg_database WHERE datname=current_database()",
        ).fetchone()
        if scope != (True, False, True, False, True, True, True, False, OWNER):
            raise TestTargetError("The runtime grants or database owner differ from the approved baseline.")
        if not cls.owner.execute("SELECT pg_try_advisory_lock(53455433)").fetchone()[0]:
            raise TestTargetError("Another limiter fixture run holds the advisory lock.")
        cls.verify_baseline()
        cls.app, cls.engine = build_app(cls.target, cls.signing_key, cls.epoch, cls.tag)
        cls.addClassCleanup(cls.engine.dispose)

    @classmethod
    def verify_baseline(cls):
        verify_identity(cls.owner.execute(IDENTITY).fetchone(), OWNER, cls.epoch)
        verify_identity(cls.observer.execute(IDENTITY).fetchone(), RUNTIME, cls.epoch)
        if cls.observer.execute("SELECT version_num FROM public.alembic_version").fetchall() != [
            ("0002_auth_attempt_buckets",),
        ]:
            raise TestTargetError("Unexpected migration revision.")
        if any(cls.observer.execute("SELECT EXISTS (SELECT FROM public." + table + ")").fetchone()[0]
               for table in ("users", "account_profiles", "appointments")):
            raise TestTargetError("The approved database contains unexpected application records.")
        if cls.rows() != PRESERVED:
            raise TestTargetError("Unexpected limiter baseline. No fixture keys were claimed.")
        cls.require_exclusive(cls.observer)

    @classmethod
    def require_exclusive(cls, connection):
        # Clear transaction-cached activity statistics before the final census.
        connection.execute("SELECT pg_stat_clear_snapshot()")
        outsiders = connection.execute(
            "SELECT pid FROM pg_stat_activity WHERE datname=current_database() "
            "AND backend_type='client backend' AND application_name IS DISTINCT FROM %s", (cls.tag,),
        ).fetchall()
        if outsiders:
            raise TestTargetError("Exclusive fixture access refused: unrelated clients are connected.")

    @classmethod
    def rows(cls):
        return {key: (window, count) for key, window, count in cls.observer.execute(
            "SELECT bucket, window_id, attempts FROM public.auth_attempt_buckets",
        )}

    def setUp(self):
        if self.worker_launches:
            raise TestTargetError("Fixture setup refused because a previous worker did not exit.")
        self.verify_baseline()
        self.assertEqual((WINDOW_SECONDS, SOURCE_BUCKETS, POLICIES["login"]), (300, 65536, LOGIN))
        self.owned = set()
        self.expected_rows = {}
        self.addCleanup(self.cleanup_fixtures)

    def claim(self, count=2):
        addresses = []
        self.require_exclusive(self.observer)
        state = self.rows()
        if GLOBAL in state or self.owned or state != PRESERVED:
            raise TestTargetError("Fixture keys are already occupied or the baseline changed.")
        for suffix in range(1, 255):
            address = f"192.0.2.{suffix}"
            key = source_key(self.signing_key, address)
            if key not in state and key not in self.owned:
                addresses.append((address, key))
                self.owned.add(key)
            if len(addresses) == count:
                self.owned.add(GLOBAL)
                return addresses
        raise TestTargetError("Could not claim distinct source buckets.")

    def cleanup_fixtures(self):
        if not self.owned:
            return
        if self.worker_launches:
            raise self.unconfirmed_workers()
        if local_server_epoch() != self.epoch:
            raise TestTargetError("Cleanup refused because the local listener changed.")
        verify_identity(self.owner.execute(IDENTITY).fetchone(), OWNER, self.epoch)
        if any(key != GLOBAL and not 0 <= key < SOURCE_BUCKETS for key in self.owned):
            raise TestTargetError("Cleanup refused because fixture ownership is uncertain.")
        with self.owner.transaction():
            self.owner.execute("LOCK TABLE public.auth_attempt_buckets IN SHARE ROW EXCLUSIVE MODE")
            self.require_exclusive(self.owner)
            if self.fixture_rows(self.owner) != self.expected_rows:
                raise TestTargetError("Cleanup refused: a fixture row is unexpected or has changed.")
            if not self.expected_rows:
                return
            removed = self.owner.execute(
                "DELETE FROM public.auth_attempt_buckets "
                "WHERE bucket = ANY(%s) AND bucket BETWEEN -1 AND 65535 RETURNING bucket",
                (sorted(self.expected_rows),),
            ).fetchall()
            if {row[0] for row in removed} != self.expected_rows.keys():
                raise TestTargetError("Cleanup key set changed; the deletion was rolled back.")
        print(f"Fixture cleanup — claimed {sorted(self.owned)}, removed {sorted(row[0] for row in removed)}")
        self.verify_baseline()

    def fixture_rows(self, connection):
        rows = {key: (window, count, xmin, ctid) for key, window, count, xmin, ctid in connection.execute(
            "SELECT bucket, window_id, attempts, xmin::text, ctid::text FROM public.auth_attempt_buckets",
        )}
        if (any(rows.get(key, ())[:2] != value for key, value in PRESERVED.items())
                or set(rows) - self.owned - PRESERVED.keys()):
            raise TestTargetError("The preserved rows changed or unclaimed rows appeared.")
        return {key: value for key, value in rows.items() if key in self.owned}

    def expect_state(self, expected):
        self.require_exclusive(self.observer)
        snapshot = self.fixture_rows(self.observer)
        self.assertEqual({key: row[:2] for key, row in snapshot.items()}, expected)
        for key, previous in self.expected_rows.items():
            if expected.get(key) == previous[:2] and snapshot[key] != previous:
                raise TestTargetError("An unchanged fixture counter has a different row identity.")
        self.expected_rows = snapshot

    def now(self):
        return self.observer.execute("SELECT extract(epoch FROM clock_timestamp())").fetchone()[0]

    def current_window(self):
        now = self.now()
        deadline = time.monotonic() + 46
        while int(now) % WINDOW_SECONDS >= WINDOW_SECONDS - 45:
            if time.monotonic() >= deadline:
                self.skipTest("Inconclusive: the database clock did not reach the next safe window.")
            Event().wait(0.25)
            now = self.now()
        return int(now) // WINDOW_SECONDS

    def seed(self, key, window, attempts):
        if key not in self.owned:
            raise TestTargetError("Cannot seed an unclaimed bucket.")
        self.require_exclusive(self.owner)
        stamp = self.owner.execute(
            "INSERT INTO public.auth_attempt_buckets (bucket,window_id,attempts) VALUES (%s,%s,%s) "
            "RETURNING window_id, attempts, xmin::text, ctid::text",
            (key, window, attempts),
        ).fetchone()
        self.expected_rows[key] = stamp

    def state(self):
        return {key: value for key, value in self.rows().items() if key in self.owned}

    def check_response(self, result, status):
        response, _, authenticated, request_markers = result
        self.assertTrue(response.status_code == status, "Unexpected HTTP status.")
        self.assertTrue(not authenticated, "An authenticated session was created.")
        if status == 503:
            self.assertTrue(response.headers.get("Cache-Control") == "no-store", "Expected no-store.")
            self.assertTrue("Retry-After" not in response.headers, "Unexpected Retry-After header.")
            self.assertTrue(b"temporarily unavailable" in response.data, "Expected a sanitized unavailable message.")
            header_data = "\n".join(f"{name}: {value}" for name, value in response.headers)
            for marker in ("Traceback", "INSERT INTO", "clock_timestamp", "postgresql://",
                           "postgresql+psycopg://", "SQLSTATE", HOST, DATABASE, RUNTIME,
                           OWNER, *self.protected_values, *request_markers):
                self.assertTrue(marker.encode() not in response.data and marker not in header_data,
                                "Response contains protected details.")
        return response

    def retry_delay(self, response):
        raw = response.headers.get("Retry-After", "")
        self.assertTrue(bool(re.fullmatch(r"[0-9]{1,3}", raw)), "Expected an integer Retry-After header.")
        return int(raw)

    def race(self, addresses):
        gate = Barrier(len(addresses), timeout=8)
        def contender(address):
            gate.wait()
            return login(self.app, address)
        with ThreadPoolExecutor(max_workers=len(addresses)) as pool:
            jobs = [pool.submit(contender, address) for address in addresses]
            return [job.result(timeout=12) for job in jobs]

    def test_source_quota_and_independent_source(self):
        (a, ka), (b, kb) = self.claim()
        window = self.current_window()
        self.seed(ka, window, 14)
        self.check_response(login(self.app, a), 401)
        self.check_response(login(self.app, a), 429)
        self.check_response(login(self.app, b), 401)
        self.expect_state({ka: (window, 15), kb: (window, 1), GLOBAL: (window, 2)})

    def test_global_quota_race(self):
        candidates = self.claim(4)
        window = self.current_window()
        self.seed(GLOBAL, window, 299)
        pids = []
        reservations_ready = Barrier(len(candidates), timeout=8)
        def observe(connection, cursor, statement, parameters, context, many):
            if reservations(statement, parameters) and parameters["bucket"] != GLOBAL:
                pids.append(cursor.connection.info.backend_pid)
                reservations_ready.wait()
        with listen(self.engine, "before_cursor_execute", observe):
            results = self.race([address for address, _ in candidates])
        self.assertCountEqual([r[0].status_code for r in results], [401, 429, 429, 429])
        self.assertGreater(len(set(pids)), 1, "No independent limiter connections observed.")
        winner = next(key for (_, key), result in zip(candidates, results) if result[0].status_code == 401)
        self.expect_state({GLOBAL: (window, 300), winner: (window, 1)})

    def test_global_denial_rolls_back_new_and_existing_source(self):
        (a, _), (b, kb) = self.claim()
        window = self.current_window()
        self.seed(kb, window, 5)
        self.seed(GLOBAL, window, 300)
        before = self.state()
        for address in (a, b):
            response = self.check_response(login(self.app, address), 429)
            self.assertTrue(1 <= self.retry_delay(response) <= 300, "Retry-After falls outside the window.")
            self.expect_state(before)

    def test_statement_timeout_and_connection_recovery(self):
        (address, key), = self.claim(1)
        self.current_window()
        errors, backends = [], []
        def delay(cursor, statement, parameters, context):
            if reservations(statement, parameters) and parameters["bucket"] == GLOBAL:
                cursor.execute("SELECT pg_backend_pid(), current_setting('statement_timeout'), "
                               "current_setting('lock_timeout')")
                backends.append(cursor.fetchone())
                cursor.execute("SELECT pg_sleep(3)")
        def capture(context):
            errors.append(getattr(context.original_exception, "sqlstate", None))
        with self.engine.connect() as baseline_connection:
            baseline = self.settings(baseline_connection)
        with listen(self.engine, "do_execute", delay), listen(self.engine, "handle_error", capture):
            result = login(self.app, address)
        self.check_response(result, 503)
        self.assertEqual(errors, ["57014"])
        self.assertEqual([settings[1:] for settings in backends], [("2s", "1s")])
        self.assertLess(result[1], 5)
        self.assertGreaterEqual(result[1], 1.8)
        self.expect_state({})
        with ExitStack() as held:
            after = [self.settings(held.enter_context(self.engine.connect()))
                     for _ in range(self.engine.pool.size())]
        self.assertTrue(all(row[1:] == baseline[1:] for row in after))
        print(f"Statement timeout — {result[1]:.3f}s, SQLSTATE 57014; "
              f"reused backend: {backends[0][0] in {row[0] for row in after}}")
        self.check_response(login(self.app, address), 401)
        window = int(self.now()) // WINDOW_SECONDS
        self.expect_state({GLOBAL: (window, 1), key: (window, 1)})

    @staticmethod
    def settings(connection):
        return tuple(connection.exec_driver_sql(
            "SELECT pg_backend_pid(), current_setting('statement_timeout'), current_setting('lock_timeout')",
        ).one())

    def test_pool_checkout_timeout_is_sanitized(self):
        (address, _), = self.claim(1)
        errors = []
        reserve = auth_routes.retry_after

        def observe(action):
            try:
                return reserve(action)
            except Exception as error:
                errors.append(error)
                raise

        with ExitStack() as held, patch.object(auth_routes, "retry_after", side_effect=observe):
            for _ in range(self.engine.pool.size()):
                held.enter_context(self.engine.connect())
            result = login(self.app, address)
        require_checkout_timeout(errors, result[1], self.engine.pool.timeout())
        self.check_response(result, 503)
        self.expect_state({})

    @contextmanager
    def waiting_request(self, address, key):
        sent, details = Event(), {}
        def capture(connection, cursor, statement, parameters, context, many):
            if reservations(statement, parameters) and parameters["bucket"] == key:
                details.update(pid=cursor.connection.info.backend_pid, window=parameters["window"])
                sent.set()
            if "clock_timestamp()" in statement and "auth_attempt_buckets" in statement:
                details["fresh_query"] = self.now()
        def capture_error(context):
            details["sqlstate"] = getattr(context.original_exception, "sqlstate", None)
        with listen(self.engine, "before_cursor_execute", capture), \
                listen(self.engine, "handle_error", capture_error), ThreadPoolExecutor(max_workers=1) as pool:
            try:
                yield pool.submit(login, self.app, address), sent, details
            finally:
                if self.owner.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                    self.owner.execute("ROLLBACK")

    def wait_blocker(self, holder, sent, details, until):
        if not sent.wait(timeout=0.25):
            return False
        while time.monotonic() < until:
            blockers = self.observer.execute("SELECT pg_blocking_pids(%s)", (details["pid"],)).fetchone()[0]
            if holder in blockers:
                return True
            Event().wait(0.015)
        return False

    def hold_bucket(self, key):
        self.owner.execute("BEGIN")
        try:
            self.owner.execute("SELECT bucket FROM public.auth_attempt_buckets WHERE bucket=%s FOR UPDATE", (key,))
            return self.owner.info.backend_pid
        except BaseException:
            self.owner.execute("ROLLBACK")
            raise

    def test_lock_timeout_rolls_back_partial_source(self):
        (address, key), = self.claim(1)
        window = self.current_window()
        self.seed(GLOBAL, window, 1)
        errors = []
        def capture(context):
            errors.append(getattr(context.original_exception, "sqlstate", None))
        holder = self.hold_bucket(GLOBAL)
        with listen(self.engine, "handle_error", capture), self.waiting_request(address, GLOBAL) as pending:
            job, sent, details = pending
            blocked = self.wait_blocker(holder, sent, details, time.monotonic() + 0.65)
            result = job.result(timeout=6)
        self.assertTrue(blocked)
        self.check_response(result, 503)
        self.assertEqual(errors, ["55P03"])
        self.assertLess(result[1], 4)
        self.assertGreaterEqual(result[1], 0.8)
        self.expect_state({GLOBAL: (window, 1)})
        self.check_response(login(self.app, address), 401)
        self.expect_state({GLOBAL: (window, 2), key: (window, 1)})
        print(f"Lock timeout — {result[1]:.3f}s, SQLSTATE 55P03")

    def rollover(self, global_denial=False, expired=False):
        (address, key), = self.claim(1)
        blocker = GLOBAL if global_denial else key
        start = self.now()
        old_window = int(start) // WINDOW_SECONDS
        boundary = (old_window + 1) * WINDOW_SECONDS
        if boundary - start < 3:
            self.skipTest("Inconclusive: too late to prepare the next rollover.")
        self.seed(blocker, old_window, 300 if global_denial else 15)
        deadline = time.monotonic() + 305
        while (remaining := boundary - self.now()) > 0.48 and time.monotonic() < deadline:
            Event().wait(min(0.5, max(0.01, float(remaining) - 0.48)))
        if not 0.20 < boundary - self.now() <= 0.50:
            self.skipTest("Inconclusive: missed the rollover launch window.")
        holder = self.hold_bucket(blocker)
        with self.waiting_request(address, blocker) as pending:
            job, sent, details = pending
            synchronized = False
            try:
                synchronized = self.wait_blocker(holder, sent, details, time.monotonic() + 0.35)
                synchronized = synchronized and details.get("window") == old_window and self.now() < boundary
                if synchronized:
                    while self.now() < boundary and time.monotonic() < deadline:
                        Event().wait(0.006)
                    synchronized = self.now() >= boundary
                if synchronized and not expired:
                    self.require_exclusive(self.owner)
                    self.owner.execute(
                        "UPDATE public.auth_attempt_buckets SET window_id=%s,attempts=1 WHERE bucket=%s",
                        (old_window + 1, blocker),
                    )
                self.owner.execute("COMMIT" if synchronized else "ROLLBACK")
            finally:
                if self.owner.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                    self.owner.execute("ROLLBACK")
            result = job.result(timeout=6)
        if not synchronized or details.get("sqlstate") == "55P03":
            self.skipTest("Inconclusive: database contention did not cross the boundary inside the lock budget.")
        response = self.check_response(result, 429)
        window = old_window if expired else old_window + 1
        end = (window + 1) * WINDOW_SECONDS
        lower = max(1, math.ceil(end - self.now()))
        upper = max(1, math.ceil(end - details["fresh_query"]))
        delay = self.retry_delay(response)
        self.assertTrue(lower <= delay <= upper, "Retry-After does not match the rejecting window.")
        if expired:
            self.assertTrue(delay == 1, "Expired windows must use a one-second retry delay.")
        self.expect_state({blocker: (window, 15 if expired else 1)})

    def test_source_rollover(self):
        self.rollover()

    def test_global_rollover(self):
        self.rollover(global_denial=True)

    def test_expired_window_delay_floor(self):
        self.rollover(expired=True)

    def process_race(self, addresses):
        context = multiprocessing.get_context("spawn")
        gate, results = context.Barrier(2), context.Queue()
        processes = []
        try:
            for address in addresses:
                p = context.Process(target=process_worker, args=(
                    self.target, self.signing_key, self.epoch, self.tag, gate, results, address,
                ))
                launch = WorkerLaunch(p)
                self.worker_launches.append(launch)
                p.start()
                launch.started = True
                processes.append(p)
            replies = [results.get(timeout=20) for _ in range(2)]
            for p in processes:
                p.join(timeout=5)
                self.assertEqual(p.exitcode, 0)
            self.assertEqual({row[0] for row in replies}, {p.pid for p in processes})
            self.assertCountEqual([row[2] for row in replies], [401, 429])
            self.assertFalse(any(row[3] for row in replies))
            return next(row[1] for row in replies if row[2] == 401)
        except Empty:
            self.fail("Worker result deadline expired.")
        finally:
            try:
                self.stop_workers()
            finally:
                results.close()
                results.join_thread()

    def unconfirmed_workers(self):
        pids = sorted(launch.pid for launch in self.worker_launches if launch.pid is not None)
        unknown = sum(launch.pid is None for launch in self.worker_launches)
        return TestTargetError(f"Worker exit unconfirmed for PIDs {pids} and {unknown} unknown PID(s); "
                               f"preserving fixture keys {sorted(self.owned)}.")

    def stop_workers(self):
        for launch in self.worker_launches[:]:
            process = launch.process
            try:
                launch.pid = process.pid
                if not launch.started and launch.pid is None:
                    # start() can raise after spawning but before exposing a handle.
                    continue
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=5)
                if not process.is_alive() and process.exitcode is not None:
                    self.worker_launches.remove(launch)
                    process.close()
            except (OSError, ValueError):
                # Keep the worker marked as potentially alive if exit was not confirmed.
                continue
        if self.worker_launches:
            raise self.unconfirmed_workers()

    def test_processes_share_source_quota(self):
        (address, key), = self.claim(1)
        window = self.current_window()
        self.seed(key, window, 14)
        self.process_race((address, address))
        self.expect_state({key: (window, 15), GLOBAL: (window, 1)})

    def test_processes_share_global_quota(self):
        candidates = self.claim()
        window = self.current_window()
        self.seed(GLOBAL, window, 299)
        winner = self.process_race([address for address, _ in candidates])
        self.expect_state({GLOBAL: (window, 300), dict(candidates)[winner]: (window, 1)})


@contextmanager
def listen(engine, name, callback):
    event.listen(engine, name, callback)
    try:
        yield
    finally:
        event.remove(engine, name, callback)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PostgresLimiterVerification)
    protected = [os.environ.get(OWNER_PASSWORD), os.environ.get("SOLACE_TEST_DATABASE_URL")]
    try:
        protected.append(approved_target(os.environ).password)
    except TestTargetError:
        pass
    output = io.StringIO()
    outcome = unittest.TextTestRunner(stream=output, verbosity=2).run(suite)
    report = output.getvalue()
    for value in sorted(filter(None, protected), key=len, reverse=True):
        report = report.replace(value, "[redacted]")
    print(re.sub(r"postgres(?:ql)?(?:\+psycopg)?://[^\s'\"]+", "[redacted URL]", report), file=sys.stderr)
    sys.exit(0 if outcome.wasSuccessful() and not outcome.skipped else 1)
