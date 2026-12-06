import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app_factory import create_app
from extensions import db


ROOT = "/api/conversations"
MESSAGES = ROOT + "/19/messages"
TOKEN = {"X-CSRF-Token": "fixture-token"}


def message(id):
    return SimpleNamespace(id=id, conversation_id=19, sender_id=7, body=f"Message {id}",
                           created_at=datetime(2026, 12, 2, tzinfo=timezone.utc))


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(Engine, "connect", side_effect=AssertionError("Unexpected database connection")))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "fixture-only", "SQLALCHEMY_DATABASE_URI": "sqlite://"})
        self.client = self.app.test_client()
        self.lookup = self.enterContext(patch.object(db.session, "get"))
        self.scalar = self.enterContext(patch.object(db.session, "scalar"))
        self.rows = self.enterContext(patch.object(db.session, "scalars"))

    def sign_in(self, role="client", status="active", account_id=7):
        self.lookup.return_value = SimpleNamespace(id=account_id, role=role, status=status, name="Fixture account")
        with self.client.session_transaction() as session:
            session.update(user_id=account_id, csrf_token=TOKEN["X-CSRF-Token"])

    def test_login_and_active_role_required(self):
        for expected, login in [(401, None), (403, ("admin", "active")), (403, ("therapist", "pending"))]:
            if login:
                self.sign_in(*login)
            self.assertEqual(self.client.get(ROOT).status_code, expected)
            self.assertEqual(self.client.get(MESSAGES).status_code, expected)
            self.assertEqual(self.client.post(MESSAGES, json={"body": "Hello"}, headers=TOKEN).status_code, expected)
        self.rows.assert_not_called()
        self.scalar.assert_not_called()

    def test_shared_page_preserves_role_navigation_and_csrf(self):
        for role, own, other in [("client", "/chats", "/therapist/chats"), ("therapist", "/therapist/chats", "/chats")]:
            self.sign_in(role)
            page = self.client.get(own)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'data-conversations-url="/api/conversations"', page.data)
            self.assertIn(b'New conversation', page.data)
            self.assertIn(b'name="csrf_token" type="hidden" value="fixture-token"', page.data)
            self.assertIn(f'href="{own}" aria-current="page"'.encode(), page.data)
            self.assertEqual(self.client.get(other).status_code, 403)
        self.rows.assert_not_called()

    def test_lists_only_role_scoped_conversations_with_stable_newest_order(self):
        self.sign_in("therapist")
        self.rows.return_value = [SimpleNamespace(id=19, client=SimpleNamespace(name="Client pseudonym"))]
        result = self.client.get(ROOT)
        self.assertEqual(result.json, {"conversations": [{"id": "19", "participant": {"name": "Client pseudonym"}}]})
        query = self.rows.call_args.args[0]
        self.assertIn("WHERE conversations.therapist_id =", str(query))
        self.assertIn("ORDER BY conversations.created_at DESC, conversations.id DESC", str(query))
        self.assertIn(7, query.compile().params.values())

    def test_participant_reads_chronological_page_and_cursor(self):
        self.sign_in()
        self.scalar.return_value = object()
        self.rows.return_value = [message(8), message(7), message(6)]
        result = self.client.get(MESSAGES + "?limit=2&before=9")
        self.assertEqual(result.status_code, 200)
        self.assertEqual([item["id"] for item in result.json["messages"]], ["7", "8"])
        self.assertEqual(result.json["next_before"], "7")
        self.assertIn("WHERE conversations.client_id =", str(self.scalar.call_args.args[0]))
        query = self.rows.call_args.args[0]
        self.assertIn("messages.id <", str(query))
        self.assertIn("ORDER BY messages.id DESC", str(query))
        self.assertIn(9, query.compile().params.values())

    def test_invalid_pagination_and_ids(self):
        self.sign_in()
        self.scalar.return_value = object()
        self.assertEqual(self.client.get(MESSAGES + "?before=0").status_code, 400)
        self.assertEqual(self.client.get(ROOT + f"/{2**63}/messages").status_code, 404)
        self.rows.assert_not_called()

    def test_nonparticipant_cannot_read_or_send(self):
        self.sign_in()
        self.scalar.return_value = None
        self.assertEqual(self.client.get(MESSAGES).status_code, 404)
        with patch.object(db.session, "add") as add:
            self.assertEqual(self.client.post(MESSAGES, json={"body": "Hello"}, headers=TOKEN).status_code, 404)
            add.assert_not_called()
        self.rows.assert_not_called()

    def test_message_requires_csrf_and_valid_string(self):
        self.sign_in()
        self.assertEqual(self.client.post(MESSAGES, json={"body": "Hello"}).status_code, 403)
        for payload in ([], {}, {"body": False}, {"body": " "}, {"body": "a" * 5001}, {"body": "bad\x00"}):
            self.assertEqual(self.client.post(MESSAGES, json=payload, headers=TOKEN).status_code, 400)
        self.scalar.assert_not_called()

    def test_participant_can_send_and_sender_is_bound_to_session(self):
        self.sign_in()
        self.scalar.return_value = object()
        with patch.object(db.session, "add") as add, patch.object(db.session, "flush") as flush, patch.object(
            db.session, "commit",
        ) as commit:
            def populate():
                row = add.call_args.args[0]
                row.id, row.created_at = 10, message(10).created_at
            flush.side_effect = populate
            result = self.client.post(MESSAGES, json={"body": " Hello ", "sender_id": 99}, headers=TOKEN)
            commit.assert_called_once()
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.json["message"]["sender_id"], "7")
        self.assertEqual(result.json["message"]["body"], "Hello")
        self.assertIn("FOR UPDATE", str(self.scalar.call_args.args[0]))

    def test_missing_storage_is_distinct_from_empty_conversations(self):
        self.sign_in()
        self.rows.return_value = []
        self.assertEqual(self.client.get(ROOT).json, {"conversations": []})
        original = Exception("internal database details")
        original.sqlstate = "42P01"
        self.rows.side_effect = ProgrammingError("SELECT", {}, original)
        with patch.object(db.session, "rollback") as rollback:
            result = self.client.get(ROOT)
            rollback.assert_called_once()
        self.assertEqual(result.status_code, 503)
        self.assertIn("storage is unavailable", result.json["error"])
        self.assertNotIn("internal", result.json["error"])

    def test_recipients_expose_only_opposite_role_active_account_fields(self):
        for role, peer_role in [("client", "therapist"), ("therapist", "client")]:
            self.sign_in(role)
            with patch.object(db.session, "execute", return_value=[
                SimpleNamespace(id=12, name="Peer", role=peer_role, email="private@example.invalid"),
            ]) as query:
                result = self.client.get(ROOT + "/recipients")
            self.assertEqual(result.json, {"recipients": [{"id": "12", "name": "Peer", "role": peer_role}]})
            statement = query.call_args.args[0]
            self.assertIn(peer_role, statement.compile().params.values())
            self.assertIn("active", statement.compile().params.values())
            self.assertNotIn("users.email", str(statement))

    def test_creation_requires_active_allowed_role_and_csrf(self):
        def create(headers=TOKEN):
            return self.client.post(ROOT, json={"recipient_id": "12"}, headers=headers)

        self.assertEqual(create().status_code, 401)
        for role, status in [("client", "suspended"), ("therapist", "suspended"),
                             ("therapist", "pending"), ("admin", "active")]:
            self.sign_in(role, status)
            self.assertEqual(create().status_code, 403)
            self.assertEqual(self.client.get(ROOT + "/recipients").status_code, 403)
        self.sign_in()
        self.assertEqual(create({}).status_code, 403)
        self.scalar.assert_not_called()

    def test_recipient_validation(self):
        self.sign_in()
        for invalid in (None, True, 1.5, -1, "0", "foo", "9" * 30, 2**63):
            result = self.client.post(ROOT, json={"recipient_id": invalid}, headers=TOKEN)
            self.assertEqual(result.status_code, 400)
        self.scalar.assert_not_called()
        self.scalar.return_value = None
        self.assertEqual(self.client.post(ROOT, json={"recipient_id": "12"}, headers=TOKEN).status_code, 404)
        statement = self.scalar.call_args.args[0]
        self.assertIn("therapist", statement.compile().params.values())
        self.assertIn("active", statement.compile().params.values())

    def test_either_role_creates_the_same_pair(self):
        for role, account_id, recipient_id in [("client", 7, 12), ("therapist", 12, 7)]:
            self.sign_in(role, account_id=account_id)
            self.scalar.side_effect = [SimpleNamespace(name="Peer"), None]
            with patch.object(db.session, "add") as add, patch.object(db.session, "flush") as flush, patch.object(
                db.session, "commit",
            ) as commit:
                def assign_id():
                    add.call_args.args[0].id = 19
                flush.side_effect = assign_id
                result = self.client.post(ROOT, json={"recipient_id": str(recipient_id)}, headers=TOKEN)
                row = add.call_args.args[0]
                self.assertEqual((row.client_id, row.therapist_id), (7, 12))
                commit.assert_called_once()
            self.assertEqual(result.status_code, 201)
            self.assertEqual(result.json["conversation"], {"id": "19", "participant": {"name": "Peer"}})

    def test_existing_pair_is_returned_without_write(self):
        self.sign_in()
        self.scalar.side_effect = [SimpleNamespace(name="Peer"), SimpleNamespace(id=19)]
        with patch.object(db.session, "add") as add:
            result = self.client.post(ROOT, json={"recipient_id": "12"}, headers=TOKEN)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["conversation"]["id"], "19")
        add.assert_not_called()

    def test_concurrent_duplicate_returns_winning_row(self):
        self.sign_in()
        self.scalar.side_effect = [SimpleNamespace(name="Peer"), None, SimpleNamespace(id=19)]
        original = Exception("duplicate")
        original.sqlstate = "23505"
        original.diag = SimpleNamespace(constraint_name="uq_conversation_participants")
        with patch.object(db.session, "add"), patch.object(
            db.session, "flush", side_effect=IntegrityError("INSERT", {}, original),
        ), patch.object(db.session, "rollback") as rollback:
            result = self.client.post(ROOT, json={"recipient_id": "12"}, headers=TOKEN)
        rollback.assert_called_once()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["conversation"]["id"], "19")
