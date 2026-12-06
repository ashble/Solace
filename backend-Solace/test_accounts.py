import re
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from werkzeug.security import check_password_hash, generate_password_hash

from sqlalchemy import event, inspect, select
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError

from appointment_times import BOOKING_TIMEZONE, TIME_SLOTS
from app_factory import create_app
from extensions import db
from models.account import AccountProfile, Appointment
from models.user import User

PASSWORD = "synthetic-password-123"
OTHER_PASSWORD = "different-password-456"
TOKEN_PATTERN = rb'name="csrf_token" value="([^"]+)"'


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.configure_fixture("sqlite://")

    def configure_fixture(self, url):
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "synthetic-test-secret",
            "SQLALCHEMY_DATABASE_URI": url,
        })
        self.browser = self.app.test_client()
        with self.app.app_context():
            engine = db.engine
        self.addCleanup(engine.dispose)

        @event.listens_for(engine, "connect")
        def enforce_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys = ON")

    def prepare_fixture(self):
        # Only a disposable test-owned SQLite engine receives this schema.
        with self.app.app_context(), db.engine.begin() as connection:
            for table in db.metadata.sorted_tables:
                table.create(connection)

    def csrf(self, browser, path="/login"):
        response = browser.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(match := re.search(TOKEN_PATTERN, response.data))
        return match.group(1).decode()

    def register(self, email, **overrides):
        data = dict(name="Client Example", email=email, password=PASSWORD, confirm=PASSWORD, role="client")
        data.update(overrides)
        return self.browser.post("/register", data={**data, "csrf_token": self.csrf(self.browser, "/register")})

    def sign_in(self, browser, email, password=PASSWORD):
        return browser.post("/login", data={
            "email": email, "password": password, "csrf_token": self.csrf(browser),
        })

    def account(self, email):
        with self.app.app_context():
            return db.session.scalar(select(User).where(User.email == email))

    def add_account(self, name, email, role, status="active"):
        with self.app.app_context():
            user = User(name=name, email=email, password_hash=generate_password_hash(PASSWORD),
                        role=role, status=status)
            db.session.add(user)
            db.session.flush()
            user_id = user.id
            db.session.commit()
            return user_id

    def session_headers(self, browser, path):
        return {"X-CSRF-Token": self.csrf(browser, path)}

    def test_public_pages_do_not_initialize_database(self):
        for path in ("/", "/login", "/register"):
            self.assertEqual(self.browser.get(path).status_code, 200)
        directory = self.browser.get("/search-therapist")
        self.assertEqual(directory.status_code, 503)
        self.assertIn(b"The therapist directory is temporarily unavailable.", directory.data)
        self.assertNotIn(b"No therapists are available for booking yet.", directory.data)
        self.assertNotIn(b"no such table", directory.data)
        self.assertEqual(self.register("client@example.invalid").status_code, 503)
        with self.app.app_context():
            self.assertEqual(inspect(db.engine).get_table_names(), [])

    def test_empty_therapist_directory_is_distinct_from_unavailable_directory(self):
        self.prepare_fixture()
        directory = self.browser.get("/search-therapist")
        self.assertEqual(directory.status_code, 200)
        self.assertIn(b"No therapists are available for booking yet.", directory.data)
        self.assertNotIn(b"temporarily unavailable", directory.data)

    def test_role_navigation_links_to_connected_and_unfinished_pages(self):
        self.prepare_fixture()
        role_links = {
            "client": ("/client", (
                "/search-therapist", "/schedule", "/schedule#appointment-history", "/chats",
                "/client/therapist-profile", "/client/reports", "/client/settings/privacy",
            )),
            "therapist": ("/therapist", (
                "/therapist/bookings", "/therapist/appointments", "/therapist/appointments#appointment-history",
                "/therapist/availability", "/therapist/verification",
                "/therapist/chats", "/therapist/reports", "/therapist/settings/privacy",
            )),
            "admin": ("/admin", (
                "/admin/user-management", "/admin/therapist-verification", "/admin/reports",
                "/admin/appointments", "/admin/history", "/admin/messages", "/admin/settings/privacy",
            )),
        }
        public = self.browser.get("/")
        self.assertEqual(public.status_code, 200)
        for link in ("/", "#about", "/search-therapist", "/login", "/register"):
            self.assertIn(f'href="{link}"'.encode(), public.data)
        self.assertNotIn(b'action="/logout"', public.data)
        for role, (dashboard, links) in role_links.items():
            with self.subTest(role=role):
                email = f"{role}@example.invalid"
                self.add_account(role, email, role)
                browser = self.app.test_client()
                self.assertEqual(self.sign_in(browser, email).location, dashboard)
                page = browser.get(dashboard)
                profile = browser.get("/profile")
                self.assertEqual((page.status_code, profile.status_code), (200, 200))
                for link in (*links, dashboard, "/profile", "/settings"):
                    self.assertIn(f'href="{link}"'.encode(), page.data)
                self.assertIn(b'method="post" action="/logout"', page.data)
                self.assertNotIn(b'href="/logout"', page.data)
                self.assertIsNotNone(re.search(TOKEN_PATTERN, page.data))
                self.assertEqual(browser.get("/logout").status_code, 405)
                self.assertEqual(browser.post("/logout").status_code, 403)
                self.assertIn(b'href="/settings"', profile.data)
                for other_role, (other_dashboard, other_links) in role_links.items():
                    if other_role != role:
                        for link in (other_dashboard, *other_links):
                            self.assertNotIn(f'href="{link}"'.encode(), page.data)
                            self.assertNotIn(f'href="{link}"'.encode(), profile.data)
                self.assertIn(b"Edit Profile", profile.data)
                if role == "client":
                    self.assertIn(b"Appointment History", page.data)
                    self.assertNotIn(b"Session History", page.data)
                elif role == "admin":
                    self.assertIn(b"Active Administrators", page.data)
                    self.assertIn(b"Pending Verifications", page.data)
                    self.assertNotIn(b"Sample Reports", page.data)
                    self.assertNotIn(b"Export log", profile.data)
                    self.assertNotIn(b"Publish broadcast", profile.data)
                    self.assertNotIn(b"Run security audit", profile.data)
                    reports = browser.get("/admin/reports")
                    self.assertEqual(reports.status_code, 200)
                    self.assertIn(b"Reports are unavailable in this release.", reports.data)
                    self.assertNotIn(b"REP-1042", reports.data)

    def test_dashboard_and_placeholder_access_for_each_role(self):
        self.prepare_fixture()
        placeholders = {
            "client": ("/client/therapist-profile", "/client/reports", "/client/settings/privacy"),
            "therapist": (
                "/therapist/clients", "/therapist/availability", "/therapist/verification",
                "/therapist/reports", "/therapist/settings/privacy",
            ),
            "admin": ("/admin/appointments", "/admin/history", "/admin/messages", "/admin/settings/privacy", "/admin/reports"),
        }
        browsers = {}
        for role in placeholders:
            user_id = self.add_account(role, f"{role}@example.invalid", role)
            browsers[role] = self.app.test_client()
            with browsers[role].session_transaction() as session:
                session["user_id"] = user_id
        pending = self.app.test_client()
        pending_id = self.add_account("Pending", "pending@example.invalid", "therapist", "pending")
        with pending.session_transaction() as session:
            session["user_id"] = pending_id

        self.assertEqual(self.browser.get("/settings").location, "/login")
        self.assertEqual(pending.get("/settings").status_code, 403)
        for owner, pages in placeholders.items():
            settings = browsers[owner].get("/settings")
            self.assertEqual(settings.status_code, 200)
            self.assertIn(b"Additional settings are still being integrated.", settings.data)
            connected = {"client": ("/chats",), "therapist": ("/therapist/clients", "/therapist/chats")}.get(owner, ())
            for path in (f"/{owner}", *pages, *connected):
                with self.subTest(path=path):
                    anonymous = self.browser.get(path)
                    self.assertEqual((anonymous.status_code, anonymous.location), (302, "/login"))
                    self.assertEqual(pending.get(path).status_code, 403)
                    for role, browser in browsers.items():
                        response = browser.get(path)
                        self.assertEqual(response.status_code, 200 if role == owner else 403)
                        if role == owner and path in pages:
                            message = (
                                b"Reports are unavailable in this release." if path == "/admin/reports"
                                else b"This feature is still being integrated"
                            )
                            self.assertIn(message, response.data)
                    self.assertEqual(browsers[owner].post(path).status_code, 405)

    def test_dashboards_render_scoped_records_and_empty_states(self):
        self.prepare_fixture()
        client = self.add_account("Client Name", "client@example.invalid", "client")
        other_client = self.add_account("Other Client", "other-client@example.invalid", "client")
        therapist = self.add_account("Therapist Name", "therapist@example.invalid", "therapist")
        other_therapist = self.add_account("Other Therapist", "other-therapist@example.invalid", "therapist")
        admin = self.add_account("Admin Name", "admin@example.invalid", "admin")

        def dashboard(path, account_id):
            with self.browser.session_transaction() as session:
                session["user_id"] = account_id
            response = self.browser.get(path)
            self.assertEqual(response.status_code, 200)
            return response.data

        self.assertIn(b"You have no appointment requests yet.", dashboard("/client", client))
        self.assertIn(b"No confirmed appointments coming up.", dashboard("/therapist", therapist))
        self.assertIn(b"No pending therapist accounts.", dashboard("/admin", admin))

        with self.app.app_context():
            db.session.add_all([
                AccountProfile(user_id=client, data='{"name":"Saved Display Name"}'),
                Appointment(client_id=client, therapist_id=therapist, client="Client Name",
                            therapist="Therapist Name", date="2030-01-07", time="9:00 AM", status="Confirmed"),
                Appointment(client_id=other_client, therapist_id=other_therapist, client="Other Client",
                            therapist="Other Therapist", date="2030-01-06", time="8:00 AM", status="Confirmed"),
            ])
            db.session.commit()
        self.add_account("Pending Review", "pending-review@example.invalid", "therapist", "pending")

        client_page = dashboard("/client", client)
        self.assertIn(b"Saved Display Name", client_page)
        self.assertIn(b"Therapist Name", client_page)
        self.assertIn(b"9:00 AM PHT", client_page)
        self.assertNotIn(b"Other Therapist", client_page)
        with patch("appointment_times.booking_now", return_value=datetime(2030, 1, 5, tzinfo=BOOKING_TIMEZONE)):
            therapist_page = dashboard("/therapist", therapist)
        self.assertIn(b"Therapist Name", therapist_page)
        self.assertIn(b"9:00 AM PHT", therapist_page)
        self.assertNotIn(b"8:00 AM PHT", therapist_page)
        admin_page = dashboard("/admin", admin)
        self.assertIn(b'<p class="dashboard-count">1</p>', admin_page)
        self.assertIn(b"Pending Review", admin_page)
        self.assertIn(b'href="/admin/reports"', admin_page)
        self.assertNotIn(b"REP-1042", admin_page)

    def test_registration_hashes_password_and_validates_inputs(self):
        self.prepare_fixture()
        response = self.register("  CLIENT@Example.Invalid  ")
        self.assertEqual((response.status_code, response.location), (303, "/login"))
        self.assertIn(b"Account created", self.browser.get("/login").data)
        account = self.account("client@example.invalid")
        self.assertEqual((account.role, account.status), ("client", "active"))
        self.assertNotEqual(account.password_hash, PASSWORD)
        self.assertTrue(check_password_hash(account.password_hash, PASSWORD))
        self.assertEqual(self.register("CLIENT@example.invalid").status_code, 409)
        for email, invalid in (
            ("no-domain", {}),
            ("short@example.invalid", {"password": "short"}),
            ("mismatch@example.invalid", {"confirm": OTHER_PASSWORD}),
            ("admin@example.invalid", {"role": "admin"}),
        ):
            with self.subTest(email=email):
                self.assertEqual(self.register(email, **invalid).status_code, 400)
                self.assertIsNone(self.account(email))

    def test_login_rotates_session_and_logout_requires_csrf(self):
        self.prepare_fixture()
        account_id = self.add_account("Client Example", "client@example.invalid", "client")
        previous_token = self.csrf(self.browser)
        self.assertEqual(self.sign_in(self.browser, "client@example.invalid", OTHER_PASSWORD).status_code, 401)
        self.assertEqual(self.sign_in(self.browser, "missing@example.invalid").status_code, 401)
        response = self.sign_in(self.browser, "CLIENT@example.invalid")
        self.assertEqual((response.status_code, response.location), (303, "/client"))
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", response.headers["Set-Cookie"])
        with self.browser.session_transaction() as account_session:
            self.assertEqual(account_session["user_id"], account_id)
            self.assertNotIn("csrf_token", account_session)
            self.assertNotIn("role", account_session)
        self.assertEqual(self.browser.get("/logout").status_code, 405)
        self.assertEqual(self.browser.post("/logout", data={"csrf_token": previous_token}).status_code, 403)
        token = self.csrf(self.browser, "/client")
        self.assertNotEqual(token, previous_token)
        self.assertEqual(self.browser.post("/logout", data={"csrf_token": token}).status_code, 303)
        self.assertEqual(self.browser.get("/client").location, "/login")

    def test_pending_therapist_and_suspended_account(self):
        self.prepare_fixture()
        self.assertEqual(self.register("pending@example.invalid", role="therapist").status_code, 303)
        self.assertEqual(self.account("pending@example.invalid").status, "pending")
        self.assertEqual(self.sign_in(self.browser, "pending@example.invalid").status_code, 403)
        client_id = self.add_account("Client Example", "client@example.invalid", "client")
        self.assertEqual(self.sign_in(self.browser, "client@example.invalid").status_code, 303)
        with self.app.app_context():
            db.session.get(User, client_id).status = "suspended"
            db.session.commit()
        self.assertEqual(self.browser.get("/client").status_code, 403)
        self.assertEqual(self.browser.post("/api/appointments", json={}).status_code, 403)
        self.assertEqual(self.sign_in(self.app.test_client(), "client@example.invalid").status_code, 403)

    def test_role_guards_on_pages_and_apis(self):
        self.prepare_fixture()
        paths = {
            "client": ("/client", "/schedule", "/chats"),
            "therapist": ("/therapist", "/therapist/bookings", "/therapist/appointments"),
            "admin": ("/admin", "/admin/dashboard", "/admin/user-management", "/admin/reports", "/admin/therapist-verification"),
        }
        self.assertEqual(self.browser.put("/api/profile/client", json={}).status_code, 401)
        self.assertEqual(self.browser.post("/api/appointments", json={}).status_code, 401)
        self.assertEqual(self.browser.patch("/api/appointments/1", json={}).status_code, 401)
        for role, own_paths in paths.items():
            email = f"{role}@example.invalid"
            self.add_account(f"{role} Example", email, role)
            browser = self.app.test_client()
            self.assertEqual(self.sign_in(browser, email).location, own_paths[0])
            for owner, protected in paths.items():
                for path in protected:
                    with self.subTest(role=role, path=path):
                        self.assertEqual(self.browser.get(path).location, "/login")
                        response = browser.get(path)
                        expected = 200 if owner == role else 403
                        self.assertEqual(response.status_code, expected)
                        self.assertNotIn(b"Switch Role", response.data)
            self.assertEqual(browser.get("/settings?role=admin").status_code, 200)

    def test_therapist_decisions_require_active_admin_and_csrf(self):
        self.prepare_fixture()
        pending_id = self.add_account("Pending", "pending@example.invalid", "therapist", "pending")
        paths = [f"/admin/therapist/{action}/{pending_id}" for action in ("verify", "reject")]

        for path in paths:
            response = self.browser.post(path)
            self.assertEqual((response.status_code, response.location), (302, "/login"))

        for role in ("client", "therapist", "admin"):
            email = f"{role}@example.invalid"
            account_id = self.add_account(role, email, role)
            browser = self.app.test_client()
            self.assertEqual(self.sign_in(browser, email).status_code, 303)
            headers = self.session_headers(browser, "/login")
            for path in paths:
                with self.subTest(role=role, path=path):
                    if role == "admin":
                        self.assertEqual(browser.get(path).status_code, 405)
                        self.assertEqual(browser.post(path).status_code, 403)
                        bad_csrf = browser.post(path, data={"csrf_token": "wrong"})
                        self.assertEqual(bad_csrf.status_code, 403)
                        self.assertIn(b"Invalid or expired form token", bad_csrf.data)
                    else:
                        self.assertEqual(browser.post(path, headers=headers).status_code, 403)
            if role == "admin":
                with self.app.app_context():
                    db.session.get(User, account_id).status = "suspended"
                    db.session.commit()
                for path in paths:
                    self.assertEqual(browser.post(path, headers=headers).status_code, 403)
        self.assertEqual(self.account("pending@example.invalid").status, "pending")

    def test_therapist_decisions_validate_target_and_pending_status(self):
        self.prepare_fixture()
        self.add_account("Administrator", "admin@example.invalid", "admin")
        self.assertEqual(self.sign_in(self.browser, "admin@example.invalid").status_code, 303)
        headers = self.session_headers(self.browser, "/admin/therapist-verification")
        invalid = (("0", 404), ("-1", 404), ("unknown", 404), (str(2**63), 404), ("99999", 404))
        for action in ("verify", "reject"):
            for target, expected in invalid:
                with self.subTest(action=action, target=target):
                    response = self.browser.post(f"/admin/therapist/{action}/{target}", headers=headers)
                    self.assertEqual(response.status_code, expected)
                    if target in ("0", str(2**63), "99999"):
                        self.assertIn(b"Account was not found.", response.data)
        for role, state in (("client", "active"), ("admin", "active"),
                            ("therapist", "active"), ("therapist", "suspended")):
            email = f"{role}-{state}@example.invalid"
            target = self.add_account("Ineligible", email, role, state)
            for action in ("verify", "reject"):
                with self.subTest(action=action, role=role, state=state):
                    response = self.browser.post(f"/admin/therapist/{action}/{target}", headers=headers)
                    self.assertEqual(response.status_code, 409)
                    self.assertIn(b"Account is not a pending therapist.", response.data)
                    self.assertEqual(self.account(email).status, state)

    def test_pending_therapists_can_be_approved_or_rejected_from_queue(self):
        self.prepare_fixture()
        self.add_account("Administrator", "admin@example.invalid", "admin")
        approve_email = "approve@example.invalid"
        reject_email = "reject@example.invalid"
        for email, name in ((approve_email, "Approval Example"), (reject_email, "Rejection Example")):
            self.assertEqual(self.register(email, role="therapist", name=name).status_code, 303)
            self.assertEqual(self.sign_in(self.app.test_client(), email).status_code, 403)

        approval, rejection = (self.account(email) for email in (approve_email, reject_email))
        self.assertEqual(self.sign_in(self.browser, "admin@example.invalid").location, "/admin")
        queue_path = "/admin/therapist-verification"
        queue = self.browser.get(queue_path)
        for account in (approval, rejection):
            for action in ("verify", "reject"):
                url = f'action="/admin/therapist/{action}/{account.id}"'.encode()
                self.assertIn(url, queue.data)
        token = self.csrf(self.browser, queue_path)

        for account, action, message, status in (
            (approval, "verify", b"Therapist approved.", "active"),
            (rejection, "reject", b"Therapist rejected.", "suspended"),
        ):
            path = f"/admin/therapist/{action}/{account.id}"
            with self.subTest(action=action):
                response = self.browser.post(path, data={
                    "csrf_token": token, "role": "admin", "status": "flagged", "id": "99999",
                })
                self.assertEqual((response.status_code, response.location), (303, queue_path))
                self.assertEqual(self.account(account.email).status, status)
                updated_queue = self.browser.get(queue_path)
                self.assertIn(message, updated_queue.data)
                self.assertNotIn(account.email.encode(), updated_queue.data)
                for repeated in ("verify", "reject"):
                    stale = self.browser.post(
                        f"/admin/therapist/{repeated}/{account.id}", data={"csrf_token": token},
                    )
                    self.assertEqual(stale.status_code, 409)
                self.assertEqual(self.account(account.email).status, status)

        response = self.sign_in(self.app.test_client(), approve_email)
        self.assertEqual((response.status_code, response.location), (303, "/therapist"))
        response = self.sign_in(self.app.test_client(), reject_email)
        self.assertEqual(response.status_code, 403)
        directory = self.app.test_client().get("/search-therapist").data
        self.assertIn(b"Approval Example", directory)
        self.assertNotIn(b"Rejection Example", directory)
        self.assertIn(b"No pending therapist accounts.", self.browser.get(queue_path).data)

    def test_admin_is_provisioned_via_cli(self):
        self.prepare_fixture()
        result = self.app.test_cli_runner().invoke(
            args=["create-admin", "--name", "Administrator Example", "--email", "admin@example.invalid"],
            input=f"{PASSWORD}\n{PASSWORD}\n",
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.account("admin@example.invalid").role, "admin")
        self.assertEqual(self.sign_in(self.browser, "admin@example.invalid").location, "/admin")

    def test_profile_isolation_and_server_controlled_fields(self):
        self.prepare_fixture()
        self.add_account("First Account", "first@example.invalid", "client")
        second_id = self.add_account("Second Account", "second@example.invalid", "client")
        second = self.app.test_client()
        self.sign_in(self.browser, "first@example.invalid")
        self.sign_in(second, "second@example.invalid")
        headers = self.session_headers(self.browser, "/profile")
        self.assertEqual(self.browser.put("/api/profile/client", json={"name": "Spoofed"}).status_code, 403)
        self.assertEqual(self.browser.put("/api/profile/admin", headers=headers, json={"name": "Spoofed"}).status_code, 403)
        spoof = self.browser.put("/api/profile/client", headers=headers, json={
            "user_id": second_id, "name": "Spoofed",
        })
        self.assertEqual((spoof.status_code, spoof.json), (400, {"error": "One or more profile fields cannot be edited."}))
        for field in ("email", "role", "status", "access_level"):
            self.assertEqual(self.browser.put("/api/profile/client", headers=headers, json={field: "Spoofed"}).status_code, 400)
        result = self.browser.put("/api/profile/client", headers=headers, json={"name": "Edited First"})
        self.assertEqual(result.status_code, 200)
        self.assertIn(b"Edited First", self.browser.get("/profile?role=admin").data)
        self.assertNotIn(b"Edited First", second.get("/profile").data)
        self.assertIn(b"Second Account", second.get("/profile").data)

    def test_schedule_ui_uses_baseline_slots_and_role_guards(self):
        self.prepare_fixture()
        client = self.add_account("Client", "schedule-client@example.invalid", "client")
        pending = self.add_account("Pending", "schedule-pending@example.invalid", "therapist", "pending")
        active = self.add_account("Therapist", "schedule-therapist@example.invalid", "therapist")
        for path in ("/schedule", "/therapist", "/therapist/appointments", "/therapist/bookings"):
            response = self.browser.get(path)
            self.assertEqual((response.status_code, response.location), (302, "/login"))
        with self.browser.session_transaction() as session:
            session["user_id"] = client
        schedule = self.browser.get(f"/schedule?therapist={active}").data
        self.assertIn(b'method="post" action="/api/appointments"', schedule)
        self.assertIn(b'id="appointment-request-review"', schedule)
        self.assertIn(b'aria-labelledby="appointment-review-title"', schedule)
        self.assertIn(b'role="status"', schedule)
        self.assertIn(b"You have no appointment requests yet.", schedule)
        self.assertEqual(re.findall(rb'name="time" value="([^"]+)"', schedule), [slot.encode() for slot in TIME_SLOTS])
        self.assertIn(f'value="{active}" selected'.encode(), schedule)
        self.assertNotIn(b">Pending</option>", schedule)
        for account_id in (client, pending):
            with self.browser.session_transaction() as session:
                session["user_id"] = account_id
            for path in ("/therapist", "/therapist/appointments", "/therapist/bookings"):
                self.assertEqual(self.browser.get(path).status_code, 403)
        with self.browser.session_transaction() as session:
            session["user_id"] = active
        self.assertEqual(self.browser.get("/schedule").status_code, 403)
        dashboard = self.browser.get("/therapist").data
        self.assertIn(b'id="therapist-calendar"', dashboard)
        self.assertIn(b'aria-current="date"', dashboard)
        self.assertIn(b"No confirmed appointments coming up.", dashboard)
        for path, empty in (("/therapist/appointments", b"No appointments yet."),
                            ("/therapist/bookings", b"No bookings yet.")):
            page = self.browser.get(path).data
            self.assertIn(b'href="/therapist#therapist-calendar"', page)
            self.assertIn(empty, page)

    @patch("appointment_times.booking_now", return_value=datetime(2030, 1, 1, 9, tzinfo=BOOKING_TIMEZONE))
    def test_scheduling_uses_account_ownership_and_checks_transitions(self, clock):
        self.prepare_fixture()
        client_id = self.add_account("Booking Client", "client@example.invalid", "client")
        self.add_account("Other Client", "other-client@example.invalid", "client")
        therapist_id = self.add_account("Assigned Therapist", "therapist@example.invalid", "therapist")
        self.add_account("Other Therapist", "other-therapist@example.invalid", "therapist")
        pending_id = self.add_account("Pending Therapist", "pending@example.invalid", "therapist", "pending")
        therapist, other_therapist, other_client = (self.app.test_client() for _ in range(3))
        for browser, email in (
            (self.browser, "client@example.invalid"), (therapist, "therapist@example.invalid"),
            (other_therapist, "other-therapist@example.invalid"), (other_client, "other-client@example.invalid"),
        ):
            self.assertEqual(self.sign_in(browser, email).status_code, 303)

        directory = self.app.test_client().get("/search-therapist").data
        self.assertIn(b"Assigned Therapist", directory)
        self.assertNotIn(b"Pending Therapist", directory)
        self.assertNotIn(b"therapist@example.invalid", directory)
        schedule = self.browser.get(f"/schedule?therapist={therapist_id}").data
        self.assertIn(f'value="{therapist_id}" selected'.encode(), schedule)

        booking_date = clock.return_value.date() + timedelta(days=1)
        payload = {
            "therapist_id": therapist_id, "date": booking_date.isoformat(),
            "time": "10:00 AM", "client": "Forged identity", "client_email": "forged@example.invalid",
        }
        headers = self.session_headers(self.browser, "/schedule")
        self.assertEqual(self.browser.post("/api/appointments", json=payload).status_code, 403)
        self.assertEqual(self.browser.post("/api/appointments", headers=headers, json={**payload, "date": "2000-01-01"}).status_code, 400)
        self.assertEqual(self.browser.post("/api/appointments", headers=headers, json={**payload, "therapist_id": pending_id}).status_code, 404)
        created = self.browser.post("/api/appointments", headers=headers, json=payload)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(self.browser.post("/api/appointments", headers=headers, json=payload).status_code, 409)
        appointment_id = created.json["id"]
        with self.app.app_context():
            appointment = db.session.get(Appointment, appointment_id)
            self.assertEqual(appointment.client_account.id, client_id)
            self.assertEqual(appointment.therapist_account.id, therapist_id)
            self.assertEqual((appointment.client_id, appointment.therapist_id), (client_id, therapist_id))
            self.assertEqual((appointment.client, appointment.client_email), ("Booking Client", "client@example.invalid"))

        self.assertEqual(created.json, {
            "id": appointment_id, "status": "Pending", "therapist": "Assigned Therapist",
            "display_date": f"{booking_date:%B} {booking_date.day}, {booking_date.year}",
            "time": "10:00 AM",
        })
        persisted = self.browser.get("/schedule").get_data(as_text=True)
        self.assertIn(
            f'data-appointment-id="{appointment_id}" data-appointment-date="{payload["date"]}"',
            persisted,
        )
        self.assertIn(
            f'<div><strong>{created.json["therapist"]}</strong><p>{created.json["display_date"]} at 10:00 AM PHT</p></div>',
            persisted,
        )
        self.assertIn('<span class="dashboard-status">Pending</span>', persisted)

        self.assertIn(b"10:00 AM", self.browser.get("/schedule").data)
        self.assertNotIn(f'data-appointment-id="{appointment_id}"'.encode(), other_client.get("/schedule").data)
        self.assertIn(b"Booking Client", therapist.get("/therapist/bookings").data)
        self.assertNotIn(b"Booking Client", other_therapist.get("/therapist/appointments").data)
        other_client_headers = self.session_headers(other_client, "/schedule")
        competing = other_client.post("/api/appointments", headers=other_client_headers, json=payload)
        self.assertEqual(competing.status_code, 201)
        api = f"/api/appointments/{appointment_id}"
        therapist_headers = self.session_headers(therapist, "/therapist/bookings")
        other_headers = self.session_headers(other_therapist, "/therapist/bookings")
        self.assertEqual(self.browser.patch(api, headers=headers, json={"status": "Confirmed", "expected_status": "Pending"}).status_code, 403)
        self.assertEqual(therapist.patch(api, json={"status": "Confirmed", "expected_status": "Pending"}).status_code, 403)
        for status in ("Confirmed", "Cancelled", "Completed"):
            with self.subTest(foreign_pending_decision=status):
                response = other_therapist.patch(api, headers=other_headers, json={
                    "status": status, "expected_status": "Pending",
                })
                self.assertEqual((response.status_code, response.json), (404, {"error": "Appointment not found."}))
        denied = other_client.patch(api, headers=other_client_headers, json={
            "status": "Cancelled", "expected_status": "Pending",
        })
        self.assertEqual((denied.status_code, denied.json), (403, {"error": "You do not have access to this action."}))
        self.assertEqual(therapist.patch(api, headers=therapist_headers, json={"status": "Completed", "expected_status": "Pending"}).status_code, 409)
        for invalid in ({}, {"expected_status": "unknown"}, {"expected_status": ["Pending"]}):
            response = therapist.patch(api, headers=therapist_headers, json={"status": "Confirmed", **invalid})
            self.assertEqual(response.status_code, 400)
        decision = therapist.patch(api, headers=therapist_headers, json={
            "status": "Confirmed", "expected_status": "Pending",
        })
        self.assertEqual(decision.status_code, 200)
        for status in ("Cancelled", "Completed"):
            with self.subTest(foreign_confirmed_decision=status):
                response = other_therapist.patch(api, headers=other_headers, json={
                    "status": status, "expected_status": "Confirmed",
                })
                self.assertEqual((response.status_code, response.json), (404, {"error": "Appointment not found."}))
        self.assertEqual(decision.json["evaluated_at"], clock.return_value.timestamp())
        self.assertIn(b"10:00 AM", therapist.get("/therapist").data)
        self.assertIn(b"Confirmed", self.browser.get("/schedule").data)
        stale_reject = therapist.patch(api, headers=therapist_headers, json={
            "status": "Cancelled", "expected_status": "Pending",
        })
        self.assertEqual((stale_reject.status_code, stale_reject.json["code"]), (409, "stale_state"))
        self.assertIn(b"Confirmed", self.browser.get("/schedule").data)

        competing_api = f"/api/appointments/{competing.json['id']}"
        slot_conflict = therapist.patch(competing_api, headers=therapist_headers, json={
            "status": "Confirmed", "expected_status": "Pending",
        })
        self.assertEqual((slot_conflict.status_code, slot_conflict.json["code"]), (409, "slot_conflict"))
        repeated = therapist.patch(api, headers=therapist_headers, json={
            "status": "Confirmed", "expected_status": "Pending",
        })
        self.assertEqual((repeated.status_code, repeated.json["code"]), (409, "stale_state"))
        self.assertEqual(therapist.patch(api, headers=therapist_headers, json={
            "status": "Completed", "expected_status": "Confirmed",
        }).status_code, 200)
        self.assertEqual(therapist.patch(competing_api, headers=therapist_headers, json={
            "status": "Cancelled", "expected_status": "Pending",
        }).status_code, 200)
        stale_confirm = therapist.patch(competing_api, headers=therapist_headers, json={
            "status": "Confirmed", "expected_status": "Pending",
        })
        self.assertEqual((stale_confirm.status_code, stale_confirm.json["code"]), (409, "stale_state"))

        replacement = self.browser.post("/api/appointments", headers=headers, json=payload)
        self.assertEqual(replacement.status_code, 201)
        replacement_api = f"/api/appointments/{replacement.json['id']}"
        for expected, status in (("Pending", "Confirmed"), ("Confirmed", "Cancelled")):
            self.assertEqual(therapist.patch(replacement_api, headers=therapist_headers, json={
                "status": status, "expected_status": expected,
            }).status_code, 200)
        with self.app.app_context():
            self.assertEqual(db.session.get(Appointment, appointment_id).status, "Completed")
            self.assertEqual(db.session.get(Appointment, competing.json["id"]).status, "Cancelled")
            self.assertEqual(db.session.get(Appointment, replacement.json["id"]).status, "Cancelled")
        bookings = therapist.get("/therapist/bookings").data
        for status in (b"Pending", b"Confirmed", b"Cancelled", b"Completed"):
            self.assertIn(b'data-booking-filter="' + status + b'"', bookings)
        self.assertIn(b'data-decision-result class="booking-action-label">Completed</span>', bookings)

    @patch("appointment_times.booking_now")
    def test_manila_midnight_and_same_day_slot_cutoff(self, clock):
        self.prepare_fixture()
        self.add_account("Client", "client@example.invalid", "client")
        therapist_id = self.add_account("Therapist", "therapist@example.invalid", "therapist")
        self.assertEqual(self.sign_in(self.browser, "client@example.invalid").status_code, 303)
        queue = self.app.test_client()
        self.assertEqual(self.sign_in(queue, "therapist@example.invalid").status_code, 303)

        def freeze(hour, minute, day=1):
            clock.return_value = datetime(2030, 1, day, hour, minute, tzinfo=timezone.utc).astimezone(BOOKING_TIMEZONE)

        freeze(15, 59)
        self.assertIn(b'min="2030-01-01"', self.browser.get("/schedule").data)
        headers = self.session_headers(self.browser, "/schedule")
        test_date = "2030-01-02"

        def book(day, slot):
            return self.browser.post("/api/appointments", headers=headers, json={
                "therapist_id": therapist_id, "date": day, "time": slot,
            })

        freeze(16, 0)
        page = self.browser.get("/schedule").data
        self.assertIn(b'min="2030-01-02"', page)
        self.assertIn(b"Philippine time (PHT)", page)
        self.assertEqual(book("2030-01-01", "5:00 PM").status_code, 400)
        self.assertEqual(book("2030-02-30", "8:00 AM").status_code, 400)
        self.assertEqual(book(test_date, "08:00").status_code, 400)
        first = book(test_date, "8:00 AM")
        self.assertEqual(first.status_code, 201)

        # 01:00 UTC is 09:00 in Manila on January 2.
        freeze(1, 0, day=2)
        self.assertEqual(book(test_date, "8:00 AM").status_code, 400)
        self.assertEqual(book(test_date, "9:00 AM").status_code, 400)
        later = book(test_date, "10:00 AM")
        self.assertEqual(later.status_code, 201)
        queue_headers = self.session_headers(queue, "/therapist/bookings")
        for reservation in (first, later):
            confirmed = queue.patch(f'/api/appointments/{reservation.json["id"]}', headers=queue_headers,
                                    json={"status": "Confirmed", "expected_status": "Pending"})
            self.assertEqual(confirmed.status_code, 200)

        dashboard = queue.get("/therapist").data
        self.assertIn(b"January 2, 2030 at 10:00 AM PHT", dashboard)
        self.assertNotIn(b"January 2, 2030 at 8:00 AM PHT", dashboard)
        appointments = queue.get("/therapist/appointments").data
        self.assertIn(b'data-appointment-stat="upcoming">1<', appointments)
        self.assertIn(b'data-appointment-stat="next_session">10:00 AM PHT<', appointments)
        schedule = self.browser.get("/schedule").get_data(as_text=True)
        self.assertIn("January 2, 2030 at 10:00 AM PHT", schedule)
        self.assertIn('<span class="dashboard-status">Confirmed</span>', schedule)

    def test_unassigned_legacy_appointments_remain_inaccessible(self):
        self.prepare_fixture()
        self.add_account("Legacy Therapist", "therapist@example.invalid", "therapist")
        self.add_account("Legacy Client", "legacy@example.invalid", "client")
        with self.app.app_context():
            db.session.add(Appointment(
                id=42, client="Legacy Client", client_email="legacy@example.invalid",
                therapist="Legacy Therapist", date="2031-05-06", time="2:00 PM", status="Confirmed",
            ))
            db.session.commit()
        self.sign_in(self.browser, "therapist@example.invalid")
        self.assertNotIn(b"Legacy Client", self.browser.get("/therapist/bookings").data)
        headers = self.session_headers(self.browser, "/therapist/bookings")
        self.assertEqual(self.browser.patch("/api/appointments/42", headers=headers, json={"status": "Cancelled", "expected_status": "Pending"}).status_code, 404)
        client = self.app.test_client()
        self.sign_in(client, "legacy@example.invalid")
        self.assertNotIn("2031".encode(), client.get("/schedule").data)

    def test_database_rejects_duplicate_email_and_missing_profile_owner(self):
        self.prepare_fixture()
        self.add_account("Existing", "Upper@example.invalid", "client")
        self.assertEqual(self.register("upper@example.invalid").status_code, 409)
        with self.app.app_context():
            db.session.add(AccountProfile(user_id=9999, data="{}"))
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    def test_database_rejects_overlapping_confirmed_slots(self):
        self.prepare_fixture()
        client_id = self.add_account("First", "first@example.invalid", "client")
        other_id = self.add_account("Second", "second@example.invalid", "client")
        therapist_id = self.add_account("Therapist", "therapist@example.invalid", "therapist")
        fields = dict(client="Example", therapist="Therapist", date="2031-05-06", time="2:00 PM",
                      therapist_id=therapist_id, status="Confirmed")
        with self.app.app_context():
            db.session.add(Appointment(client_id=client_id, **fields))
            db.session.commit()
            db.session.add(Appointment(client_id=other_id, **fields))
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    def test_simultaneous_confirmations_have_one_winner(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.configure_fixture(URL.create("sqlite", database=str(Path(workspace.name, "fixture.db"))))
        self.prepare_fixture()
        first_id = self.add_account("First", "first@example.invalid", "client")
        second_id = self.add_account("Second", "second@example.invalid", "client")
        therapist_id = self.add_account("Therapist", "therapist@example.invalid", "therapist")
        with self.app.app_context():
            appointments = [
                Appointment(client_id=client_id, client="Client", therapist_id=therapist_id,
                            therapist="Therapist", date="2031-05-06", time="2:00 PM")
                for client_id in (first_id, second_id)
            ]
            db.session.add_all(appointments)
            db.session.flush()
            ids = [appointment.id for appointment in appointments]
            db.session.commit()

        barrier = Barrier(2)

        def confirm(appointment_id):
            browser = self.app.test_client()
            with browser.session_transaction() as account_session:
                account_session["user_id"] = therapist_id
                account_session["csrf_token"] = "synthetic-token"
            barrier.wait(timeout=10)
            return browser.patch(f"/api/appointments/{appointment_id}",
                                 headers={"X-CSRF-Token": "synthetic-token"},
                                 json={"status": "Confirmed", "expected_status": "Pending"}).status_code

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(confirm, ids)), [200, 409])
        with self.app.app_context():
            states = db.session.scalars(select(Appointment.status)).all()
            self.assertCountEqual(states, ["Confirmed", "Pending"])


if __name__ == "__main__":
    unittest.main()
