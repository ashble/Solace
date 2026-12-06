import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy.engine import Engine

from app_factory import create_app
from extensions import db
from models.account import Appointment


class TherapistClientsTests(unittest.TestCase):
    def setUp(self):
        blocked = patch.object(Engine, "connect", side_effect=AssertionError("Unexpected database connection"))
        blocked.start()
        self.addCleanup(blocked.stop)
        app = create_app({"TESTING": True, "SECRET_KEY": "fixture-only", "SQLALCHEMY_DATABASE_URI": "sqlite://"})
        self.browser = app.test_client()

    def request_as(self, role, appointments=(), status="active"):
        account = SimpleNamespace(id=17, name="Fixture User", role=role, status=status)
        with self.browser.session_transaction() as session:
            session["user_id"] = account.id
        with patch.object(db.session, "get", return_value=account), patch.object(
            db.session, "scalars", return_value=appointments,
        ) as lookup:
            response = self.browser.get("/therapist/clients")
        return response, lookup

    def test_only_active_therapists_may_view_the_list(self):
        self.assertEqual(self.browser.get("/therapist/clients").location, "/login")
        for role, status in [("client", "active"), ("admin", "active"), ("therapist", "pending")]:
            with self.subTest(role=role, status=status):
                response, lookup = self.request_as(role, status=status)
                self.assertEqual(response.status_code, 403)
                lookup.assert_not_called()

    def test_groups_owned_appointments_by_client_and_keeps_latest_snapshot(self):
        rows = [
            Appointment(id=1, client_id=4, client="Earlier Alias", therapist_id=17, date="2026-11-01",
                        time="9:00 AM", status="Completed", client_email="private@example.invalid"),
            Appointment(id=2, client_id=4, client="Current Alias", therapist_id=17, date="2026-11-02",
                        time="9:00 AM", status="Confirmed", client_email="private@example.invalid"),
        ]
        response, lookup = self.request_as("therapist", rows)
        self.assertEqual(response.status_code, 200)
        statement = lookup.call_args.args[0]
        self.assertIn("appointments.therapist_id =", str(statement))
        self.assertIn("appointments.client_id IS NOT NULL", str(statement))
        self.assertIn(17, statement.compile().params.values())
        self.assertIn(b"Current Alias", response.data)
        self.assertIn(b"2 appointments", response.data)
        self.assertIn(b"9:00 AM PHT", response.data)
        self.assertNotIn(b"Earlier Alias", response.data)
        self.assertNotIn(b"private@example.invalid", response.data)

    def test_empty_list_has_an_explanation(self):
        response, _ = self.request_as("therapist")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Clients will appear here", response.data)
