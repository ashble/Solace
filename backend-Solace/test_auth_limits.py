import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_address
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from sqlalchemy import select
from sqlalchemy.engine import URL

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
