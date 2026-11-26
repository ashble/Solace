"""Explicit runner: python -B backend-Solace/test_postgres_integration.py."""

import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event, Lock
from time import monotonic

from flask import current_app, has_app_context
from sqlalchemy import delete, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from werkzeug.security import generate_password_hash

from appointment_times import booking_now
from extensions import db
from models.account import AccountProfile, Appointment
from models.user import User
from postgres_test_target import create_live_test_app


def load_tests(loader, tests, pattern):
    # Discovery (including an explicitly targeted discovery command) never runs live tests.
    return unittest.TestSuite()


class PostgreSQLIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, cls.engine = create_live_test_app(os.environ)
        cls.addClassCleanup(cls.engine.dispose)
        cls.day = (booking_now().date() + timedelta(days=7)).isoformat()

    def setUp(self):
        self.run_id = secrets.token_hex(10)
        self.ids = {User: set(), AccountProfile: set(), Appointment: set()}
        self.tracking_lock = Lock()
        event.listen(Session, "after_flush", self.track_inserts)
        self.addCleanup(self.cleanup_records)
        self.addCleanup(event.remove, Session, "after_flush", self.track_inserts)

    def track_inserts(self, session, _flush_context):
        if not has_app_context() or current_app._get_current_object() is not self.app:
            return
        with self.tracking_lock:
            for row in session.new:
                model = type(row)
                if model in self.ids:
                    key = row.user_id if model is AccountProfile else row.id
                    self.ids[model].add(key)

    def cleanup_records(self):
        with self.engine.begin() as connection:
            for model, key in ((Appointment, Appointment.id), (AccountProfile, AccountProfile.user_id),
                               (User, User.id)):
                if self.ids[model]:
                    connection.execute(delete(model).where(key.in_(self.ids[model])))

    def email(self, label):
        return f"{self.run_id}-{label}@example.invalid"

    def user(self, label, role):
        with self.app.app_context():
            user = User(name=label, email=self.email(label), role=role, status="active",
                        password_hash=generate_password_hash(secrets.token_urlsafe(24)))
            db.session.add(user)
            db.session.flush()
            user_id = user.id
            db.session.commit()
            return user_id

    def request_as(self, user_id, method, path, payload):
        browser = self.app.test_client()
        with browser.session_transaction() as session:
            session["user_id"] = user_id
            session["csrf_token"] = self.run_id
        return browser.open(path, method=method, json=payload, headers={"X-CSRF-Token": self.run_id})

    def book(self, client, therapist, time="9:00 AM"):
        return self.request_as(client, "POST", "/api/appointments",
                               {"therapist_id": therapist, "date": self.day, "time": time})

    def transition(self, therapist, appointment, status, expected_status="Pending"):
        return self.request_as(therapist, "PATCH", f"/api/appointments/{appointment}", {
            "status": status, "expected_status": expected_status,
        })

    def booked_id(self, response):
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["status"], "Pending")
        return response.json["id"]

    def states(self, *ids):
        with self.engine.connect() as connection:
            return dict(connection.execute(select(Appointment.id, Appointment.status)
                                           .where(Appointment.id.in_(ids))).all())

    def expect_violation(self, row, state, constraint=None):
        with self.app.app_context():
            db.session.add(row)
            with self.assertRaises(IntegrityError) as caught:
                db.session.flush()
            db.session.rollback()
            self.assertEqual(caught.exception.orig.sqlstate, state)
            if constraint:
                self.assertEqual(caught.exception.orig.diag.constraint_name, constraint)

    def test_schema_identities_defaults_checks_and_foreign_keys(self):
        client = self.user("client", "client")
        therapist = self.user("therapist", "therapist")
        appointment = self.booked_id(self.book(client, therapist))
        self.assertGreater(client, 0)
        self.assertGreater(appointment, 0)
        self.assertNotEqual(client, therapist)
        profile = self.request_as(client, "PUT", "/api/profile/client", {"bio": "Synthetic profile"})
        self.assertEqual(profile.status_code, 200)
        with self.app.app_context():
            user = db.session.get(User, client)
            profile = db.session.get(AccountProfile, client)
            self.assertEqual(profile.user.id, client)
            row = db.session.get(Appointment, appointment)
            self.assertIsNotNone(user.created_at.utcoffset())
            self.assertIsNotNone(row.created_at.utcoffset())
            self.assertEqual((row.client_id, row.therapist_id), (client, therapist))
            self.assertEqual((row.session_type, row.status, row.notes), ("Online consultation", "Pending", ""))
            legacy = Appointment(client="Synthetic legacy", therapist="Synthetic legacy",
                                 date=self.day, time="9:00 AM")
            db.session.add(legacy)
            db.session.commit()
            self.assertEqual((legacy.client_id, legacy.therapist_id, legacy.client_email),
                             (None, None, "client@solace.com"))
            with self.assertRaises(IntegrityError) as caught:
                db.session.delete(user)
                db.session.flush()
            db.session.rollback()
            self.assertEqual(caught.exception.orig.sqlstate, "23503")

        fields = {"name": "Synthetic invalid", "email": self.email("invalid"),
                  "role": "client", "status": "active", "password_hash": "unused"}
        self.expect_violation(User(**{**fields, "email": None}), "23502")
        self.expect_violation(User(**{**fields, "role": "unknown"}), "23514", "ck_users_role")
        self.expect_violation(User(**{**fields, "status": "unknown"}), "23514", "ck_users_status")
        self.expect_violation(AccountProfile(user_id=-1, data="{}"), "23503")
        fields = {"client": "Synthetic", "therapist": "Synthetic", "date": self.day, "time": "9:00 AM"}
        self.expect_violation(Appointment(**fields, status="unknown"), "23514", "ck_appointments_status")
        self.expect_violation(Appointment(**fields, client_id=-1), "23503")
        self.expect_violation(Appointment(**fields, therapist_id=-1), "23503")

    def test_concurrent_registration_and_direct_email_uniqueness(self):
        barrier = Barrier(2)
        password = secrets.token_urlsafe(24)

        def register(email):
            with self.app.app_context():
                pid = db.session.scalar(text("SELECT pg_backend_pid()"))
                browser = self.app.test_client()
                with browser.session_transaction() as session:
                    session["csrf_token"] = self.run_id
                barrier.wait(timeout=5)
                response = browser.post("/register", data={
                    "name": "Synthetic", "email": email, "role": "client",
                    "password": password, "confirm": password, "csrf_token": self.run_id,
                })
                return pid, response.status_code

        email = self.email("register")
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(register, (email, email.upper())))
        self.assertEqual(len({pid for pid, _ in results}), 2)
        self.assertCountEqual([status for _, status in results], [303, 409])
        self.expect_violation(User(name="Synthetic", email=email.upper(), role="client",
                                   status="active", password_hash="unused"), "23505", "uq_users_email_lower")
        with self.engine.connect() as connection:
            self.assertIsNotNone(connection.scalar(select(User.id).where(User.email == email)))

    def contenders(self):
        return (self.user("first", "client"), self.user("second", "client"),
                self.user("therapist", "therapist"))

    def test_partial_indexes_and_same_session_rollback(self):
        first, second, therapist = self.contenders()
        winner = self.booked_id(self.book(first, therapist))
        self.assertEqual(self.book(first, therapist).status_code, 409)
        duplicate = Appointment(client="Synthetic", therapist="Synthetic", client_id=first,
                                therapist_id=therapist, date=self.day, time="9:00 AM")
        self.expect_violation(duplicate, "23505", "uq_appointments_pending_request")
        loser = self.booked_id(self.book(second, therapist))
        self.assertEqual(self.transition(therapist, winner, "Confirmed").status_code, 200)
        with self.app.app_context():
            session = db.session()
            self.assertEqual(self.transition(therapist, loser, "Confirmed").status_code, 409)
            self.assertEqual(self.states(winner, loser), {winner: "Confirmed", loser: "Pending"})
            self.assertIs(db.session(), session)
            self.assertEqual(self.transition(therapist, winner, "Cancelled", "Confirmed").status_code, 200)
            self.assertEqual(self.transition(therapist, loser, "Confirmed").status_code, 200)
            self.assertIs(db.session(), session)
            self.assertEqual(self.transition(therapist, loser, "Completed", "Confirmed").status_code, 200)
        replacement = self.booked_id(self.book(first, therapist))
        self.assertEqual(self.transition(therapist, replacement, "Confirmed").status_code, 200)
        pending = self.booked_id(self.book(first, therapist, "10:00 AM"))
        self.assertEqual(self.transition(therapist, pending, "Cancelled").status_code, 200)
        self.booked_id(self.book(first, therapist, "10:00 AM"))
        self.assertEqual(self.states(winner, loser, replacement),
                         {winner: "Cancelled", loser: "Completed", replacement: "Confirmed"})

    def run_pair(self, first, second):
        barrier = Barrier(2)

        def invoke(operation):
            with self.app.app_context():
                pid = db.session.scalar(text("SELECT pg_backend_pid()"))
                barrier.wait(timeout=5)
                return pid, operation().status_code

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(invoke, (first, second)))
        self.assertEqual(len({pid for pid, _ in results}), 2)
        return sorted(status for _, status in results)

    def test_competing_confirmations_and_terminal_transitions(self):
        first, second, therapist = self.contenders()
        a = self.booked_id(self.book(first, therapist))
        b = self.booked_id(self.book(second, therapist))
        self.assertEqual(self.run_pair(lambda: self.transition(therapist, a, "Confirmed"),
                                       lambda: self.transition(therapist, b, "Confirmed")), [200, 409])
        states = self.states(a, b)
        self.assertCountEqual(states.values(), ["Confirmed", "Pending"])
        confirmed = next(key for key, state in states.items() if state == "Confirmed")
        stale = self.transition(therapist, confirmed, "Cancelled", "Pending")
        self.assertEqual((stale.status_code, stale.json["code"]), (409, "stale_state"))
        self.assertEqual(self.states(confirmed), {confirmed: "Confirmed"})
        self.assertEqual(self.run_pair(lambda: self.transition(therapist, confirmed, "Completed", "Confirmed"),
                                       lambda: self.transition(therapist, confirmed, "Cancelled", "Confirmed")), [200, 409])
        self.assertIn(self.states(confirmed)[confirmed], {"Completed", "Cancelled"})

    def wait_for_blocker(self, blocking_pid, contender_pid):
        deadline = monotonic() + 3
        poll = Event()
        with self.engine.connect() as observer:
            while monotonic() < deadline:
                blockers = observer.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": contender_pid})
                if blocking_pid in blockers:
                    return
                poll.wait(0.025)
        self.fail("PostgreSQL did not report the expected therapist row lock wait.")

    def ordered_booking_write(self, therapist, first, second, independent=None):
        started = Event()
        worker_pid = []

        def waiting_request():
            with self.app.app_context():
                worker_pid.append(db.session.scalar(text("SELECT pg_backend_pid()")))
                started.set()
                return second()

        with ThreadPoolExecutor(max_workers=1) as worker:
            with self.app.app_context():
                try:
                    db.session.execute(select(User.id).where(User.id == therapist).with_for_update(key_share=True))
                    blocker = db.session.scalar(text("SELECT pg_backend_pid()"))
                    waiting = worker.submit(waiting_request)
                    self.assertTrue(started.wait(timeout=5))
                    self.wait_for_blocker(blocker, worker_pid[0])
                    if independent is not None:
                        # A separate app context prevents the independent request from borrowing the lock holder.
                        with self.app.app_context():
                            self.assertEqual(independent().status_code, 201)
                    result = first()
                finally:
                    db.session.rollback()
            return result, waiting.result(timeout=10)

    def test_confirmation_first_blocks_booking_and_other_therapists_proceed(self):
        first, second, therapist = self.contenders()
        other_therapist = self.user("other", "therapist")
        pending = self.booked_id(self.book(first, therapist))
        confirmed, booking = self.ordered_booking_write(
            therapist, lambda: self.transition(therapist, pending, "Confirmed"),
            lambda: self.book(second, therapist), lambda: self.book(second, other_therapist),
        )
        self.assertEqual((confirmed.status_code, booking.status_code), (200, 409))
        self.assertEqual(self.states(pending), {pending: "Confirmed"})

    def test_booking_first_blocks_confirmation_until_commit(self):
        first, second, therapist = self.contenders()
        pending = self.booked_id(self.book(first, therapist))
        booking, confirmed = self.ordered_booking_write(
            therapist, lambda: self.book(second, therapist),
            lambda: self.transition(therapist, pending, "Confirmed"),
        )
        booked = self.booked_id(booking)
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(self.states(pending, booked), {pending: "Confirmed", booked: "Pending"})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PostgreSQLIntegrationTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
