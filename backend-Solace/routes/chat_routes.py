from flask import Blueprint, jsonify, render_template, request
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import joinedload

from auth_helpers import account_display, account_required, csrf_required, current_user
from database import database_status, unique_conflict
from extensions import db
from models.conversation import Conversation, Message
from models.user import User

chat_bp = Blueprint("chat", __name__, url_prefix="/api/conversations")


def render_chat():
    account = current_user()
    return render_template("chats.html", role=account.role, user=account_display(account), account_id=account.id)


@chat_bp.errorhandler(DBAPIError)
def handle_chat_database_error(error):
    db.session.rollback()
    detail, status = database_status(error)
    message = "Messaging storage is unavailable. Contact the Solace team."
    if "migration" in detail:
        message = "Messaging storage is unavailable until its database migration is applied."
    return jsonify(error=message), status


def participant_conversations(account):
    participant = Conversation.client_id if account.role == "client" else Conversation.therapist_id
    return select(Conversation).where(participant == account.id)


def valid_id(value):
    return 0 < value < 2**63


def eligible_recipients(account):
    opposite_role = "therapist" if account.role == "client" else "client"
    return (User.role == opposite_role, User.status == "active", User.id != account.id)


def conversation_json(conversation, peer_name):
    return {"id": str(conversation.id), "participant": {"name": peer_name}}


def message_json(message):
    return {
        "id": str(message.id), "conversation_id": str(message.conversation_id),
        "sender_id": str(message.sender_id), "body": message.body,
        "created_at": message.created_at.isoformat(),
    }


@chat_bp.get("")
@account_required("client", "therapist")
def list_conversations():
    account = current_user()
    peer = Conversation.therapist if account.role == "client" else Conversation.client
    rows = db.session.scalars(participant_conversations(account).options(joinedload(peer)).order_by(
        Conversation.created_at.desc(), Conversation.id.desc(),
    ))
    return jsonify(conversations=[
        conversation_json(row, getattr(row, peer.key).name) for row in rows
    ])


@chat_bp.get("/recipients")
@account_required("client", "therapist")
def list_recipients():
    rows = db.session.execute(select(User.id, User.name, User.role).where(
        *eligible_recipients(current_user()),
    ).order_by(User.name, User.id))
    return jsonify(recipients=[{"id": str(row.id), "name": row.name, "role": row.role} for row in rows])


@chat_bp.post("")
@account_required("client", "therapist")
@csrf_required
def create_conversation():
    account = current_user()
    payload = request.get_json(silent=True)
    recipient_id = payload.get("recipient_id") if isinstance(payload, dict) else None
    if isinstance(recipient_id, str) and len(recipient_id) <= 19 and recipient_id.isascii() and recipient_id.isdecimal():
        recipient_id = int(recipient_id)
    if type(recipient_id) is not int or not valid_id(recipient_id):
        return jsonify(error="Choose a valid conversation recipient."), 400

    peer = db.session.scalar(select(User).where(User.id == recipient_id, *eligible_recipients(account)))
    if peer is None:
        return jsonify(error="Recipient not found."), 404
    peer_name = peer.name
    client_id, therapist_id = (account.id, recipient_id) if account.role == "client" else (recipient_id, account.id)
    pair = select(Conversation).where(Conversation.client_id == client_id, Conversation.therapist_id == therapist_id)
    existing = db.session.scalar(pair)
    if existing is not None:
        return jsonify(conversation=conversation_json(existing, peer_name)), 200

    conversation = Conversation(client_id=client_id, therapist_id=therapist_id)
    db.session.add(conversation)
    try:
        db.session.flush()
        result = conversation_json(conversation, peer_name)
        db.session.commit()
    except IntegrityError as error:
        if not unique_conflict(error, "uq_conversation_participants"):
            raise
        db.session.rollback()
        existing = db.session.scalar(pair)
        if existing is None:
            return jsonify(error="Conversation changed. Please retry."), 409
        return jsonify(conversation=conversation_json(existing, peer_name)), 200
    return jsonify(conversation=result), 201


@chat_bp.get("/<int:conversation_id>/messages")
@account_required("client", "therapist")
def fetch_messages(conversation_id):
    if not valid_id(conversation_id) or db.session.scalar(
        participant_conversations(current_user()).where(Conversation.id == conversation_id)
    ) is None:
        return jsonify(error="Conversation not found."), 404
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        before = request.args.get("before")
        before = int(before) if before is not None else None
        if before is not None and not valid_id(before):
            raise ValueError
    except ValueError:
        return jsonify(error="Invalid pagination parameters."), 400

    query = select(Message).where(Message.conversation_id == conversation_id)
    if before is not None:
        query = query.where(Message.id < before)
    rows = list(db.session.scalars(query.order_by(Message.id.desc()).limit(limit + 1)))
    next_before = str(rows[limit - 1].id) if len(rows) > limit else None
    return jsonify(messages=[message_json(row) for row in reversed(rows[:limit])], next_before=next_before)


@chat_bp.post("/<int:conversation_id>/messages")
@account_required("client", "therapist")
@csrf_required
def send_message(conversation_id):
    account = current_user()
    payload = request.get_json(silent=True)
    body = payload.get("body") if isinstance(payload, dict) else None
    body = body.strip() if isinstance(body, str) else ""
    if not 1 <= len(body) <= 5000 or "\x00" in body:
        return jsonify(error="Message must contain 1 to 5000 valid characters."), 400
    try:
        body.encode("utf-8")
    except UnicodeEncodeError:
        return jsonify(error="Message must be valid Unicode text."), 400
    if not valid_id(conversation_id) or db.session.scalar(
        participant_conversations(account).where(Conversation.id == conversation_id).with_for_update()
    ) is None:
        return jsonify(error="Conversation not found."), 404

    message = Message(conversation_id=conversation_id, sender_id=account.id, body=body)
    db.session.add(message)
    db.session.flush()
    result = message_json(message)
    db.session.commit()
    return jsonify(message=result), 201
