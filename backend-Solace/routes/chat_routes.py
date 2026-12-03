from flask import Blueprint, jsonify, request
from sqlalchemy import or_
from extensions import db
from models import Appointment, Conversation, Message, TherapistProfile, User
from auth_helpers import current_user, csrf_required, role_required
from session_helpers import is_video_session, session_window_state

chat_bp = Blueprint("chat", __name__, url_prefix="/api/conversations")


def is_participant(conversation, user_id):
    return conversation and user_id in {conversation.client_id, conversation.therapist_id}


def message_json(message):
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "sender_id": message.sender_id,
        "body": message.body,
        "created_at": message.created_at.isoformat(),
    }


def _clean_sort_name(name):
    lowered = str(name or "").strip().lower()
    for prefix in ("dr. ", "dr ", "mr. ", "mrs. ", "ms. "):
        if lowered.startswith(prefix):
            return lowered[len(prefix):].strip()
    return lowered


def _match_rank(name, query):
    if not query:
        return (0, _clean_sort_name(name))
    raw = str(name or "").strip().lower()
    clean = _clean_sort_name(name)
    if raw.startswith(query) or clean.startswith(query):
        return (0, clean)
    words = raw.split() + clean.split()
    if any(w.startswith(query) for w in words):
        return (1, clean)
    if query in raw:
        return (2, clean)
    return None


def _sync_session_conversations(user_id):
    appointments = (
        Appointment.query
        .filter(
            or_(Appointment.client_id == user_id, Appointment.therapist_id == user_id),
            Appointment.client_id.isnot(None),
            Appointment.therapist_id.isnot(None),
            db.func.lower(Appointment.status).notin_(["cancelled", "declined"]),
        )
        .order_by(Appointment.scheduled_at.desc(), Appointment.id.desc())
        .all()
    )
    latest_by_pair = {}
    for appt in appointments:
        pair = (appt.client_id, appt.therapist_id)
        if pair not in latest_by_pair:
            latest_by_pair[pair] = appt

    changed = False
    for (client_id, therapist_id), appt in latest_by_pair.items():
        conv = Conversation.query.filter_by(client_id=client_id, therapist_id=therapist_id).first()
        if not conv:
            conv = Conversation(
                client_id=client_id,
                therapist_id=therapist_id,
                conversation_type="session",
                appointment_id=appt.id,
            )
            db.session.add(conv)
            changed = True
        elif conv.conversation_type != "session" or conv.appointment_id is None:
            conv.conversation_type = "session"
            conv.appointment_id = appt.id
            changed = True
    if changed:
        db.session.commit()


def _latest_active_appointment(client_id, therapist_id):
    return (
        Appointment.query
        .filter(
            Appointment.client_id == client_id,
            Appointment.therapist_id == therapist_id,
            db.func.lower(Appointment.status).notin_(["cancelled", "declined"]),
        )
        .order_by(Appointment.scheduled_at.desc(), Appointment.id.desc())
        .first()
    )


def _demo_unlock_requested():
    flag = request.args.get("demo_unlock") or request.headers.get("X-Demo-Unlock") or ""
    return str(flag).strip().lower() in {"1", "true", "yes"}


@chat_bp.get("")
@role_required("client", "therapist")
def list_conversations():
    user = current_user()
    _sync_session_conversations(user.id)
    demo_unlock = _demo_unlock_requested()

    query = Conversation.query.filter(
        (Conversation.client_id == user.id) | (Conversation.therapist_id == user.id)
    ).order_by(Conversation.created_at.desc())
    result = []
    locked_sessions = []

    for item in query.all():
        peer = item.therapist if item.client_id == user.id else item.client
        latest = Message.query.filter_by(conversation_id=item.id).order_by(Message.id.desc()).first()
        peer_title = (
            peer.therapist_profile.practice_name
            if peer.role == "therapist" and peer.therapist_profile and peer.therapist_profile.practice_name
            else peer.role.capitalize()
        )
        category = "session" if (item.conversation_type == "session" or item.appointment_id is not None) else "normal"
        appt = item.appointment
        if category == "session" and not appt and {user.role, peer.role} == {"client", "therapist"}:
            c_id, t_id = (user.id, peer.id) if user.role == "client" else (peer.id, user.id)
            appt = _latest_active_appointment(c_id, t_id)

        appt_payload = None
        if category == "session":
            is_active_now, state, _, _ = session_window_state(appt)
            is_confirmed = bool(appt and (appt.status or "").lower() == "confirmed")
            if not (is_confirmed and (is_active_now or demo_unlock)):
                if appt and (appt.status or "").lower() in {"pending", "confirmed"}:
                    locked_sessions.append({
                        "participant_name": peer.name,
                        "date": appt.date,
                        "time": appt.time,
                        "status": appt.status,
                        "session_type": appt.session_type,
                        "state": state,
                        "can_demo_unlock": is_confirmed,
                    })
                continue

            appt_payload = {
                "id": appt.id,
                "date": appt.date,
                "time": appt.time,
                "status": appt.status,
                "session_type": appt.session_type,
                "is_video": is_video_session(appt),
                "video_url": f"/sessions/{appt.id}/video" + ("?demo=1" if (demo_unlock and not is_active_now) else "") if is_video_session(appt) else None,
                "demo_unlocked": demo_unlock and not is_active_now,
            }

        result.append({
            "id": item.id,
            "category": category,
            "participant": {
                "id": peer.id,
                "name": peer.name,
                "role": peer.role,
                "title": peer_title,
                "is_online": peer.is_online,
            },
            "appointment": appt_payload,
            "last_message": message_json(latest) if latest else None,
        })
    return jsonify(conversations=result, locked_sessions=locked_sessions)


@chat_bp.get("/candidates")
@role_required("client", "therapist")
def list_chat_candidates():
    user = current_user()
    q = str(request.args.get("q", "")).strip().lower()
    candidates = []

    if user.role == "client":
        other_clients = (
            User.query
            .filter(User.role == "client", User.status == "active", User.id != user.id)
            .all()
        )
        for peer in other_clients:
            rank = _match_rank(peer.name, q)
            if rank is None:
                continue
            candidates.append((
                rank,
                {
                    "id": peer.id,
                    "name": peer.name,
                    "role": "client",
                    "subtitle": "Client · Peer Chat",
                    "category": "normal",
                    "is_online": peer.is_online,
                },
            ))

        booked_therapist_ids = {
            appt.therapist_id
            for appt in Appointment.query.filter(
                Appointment.client_id == user.id,
                Appointment.therapist_id.isnot(None),
                db.func.lower(Appointment.status).notin_(["cancelled", "declined"]),
            ).all()
        }
        therapist_profiles = (
            TherapistProfile.query.join(User)
            .filter(TherapistProfile.is_listed.is_(True), User.role == "therapist", User.status == "active")
            .all()
        )
        for profile in therapist_profiles:
            peer = profile.user
            rank = _match_rank(peer.name, q)
            if rank is None:
                continue
            has_booking = peer.id in booked_therapist_ids
            candidates.append((
                rank,
                {
                    "id": peer.id,
                    "name": peer.name,
                    "role": "therapist",
                    "subtitle": "Booked Session · Therapist" if has_booking else (profile.practice_name or "Therapist"),
                    "category": "session" if has_booking else "normal",
                    "is_online": peer.is_online,
                },
            ))
    else:
        clients = User.query.filter(User.role == "client", User.status == "active").all()
        booked_client_ids = {
            appt.client_id
            for appt in Appointment.query.filter(
                Appointment.therapist_id == user.id,
                Appointment.client_id.isnot(None),
                db.func.lower(Appointment.status).notin_(["cancelled", "declined"]),
            ).all()
        }
        for peer in clients:
            rank = _match_rank(peer.name, q)
            if rank is None:
                continue
            has_booking = peer.id in booked_client_ids
            candidates.append((
                rank,
                {
                    "id": peer.id,
                    "name": peer.name,
                    "role": "client",
                    "subtitle": "Booked Session · Client" if has_booking else "Client",
                    "category": "session" if has_booking else "normal",
                    "is_online": peer.is_online,
                },
            ))

    candidates.sort(key=lambda pair: (pair[0][0], 0 if pair[1]["is_online"] else 1, pair[0][1]))
    return jsonify(candidates=[item for _, item in candidates[:12]])


@chat_bp.post("")
@csrf_required
@role_required("client", "therapist")
def create_conversation():
    user = current_user()
    payload = request.get_json(silent=True) or {}
    raw_peer_id = payload.get("peer_id")
    if raw_peer_id is None:
        raw_peer_id = payload.get("therapist_id") if user.role == "client" else payload.get("client_id")
    if raw_peer_id is None:
        raw_peer_id = payload.get("client_id") or payload.get("therapist_id")
    try:
        peer_id = int(raw_peer_id)
    except (TypeError, ValueError):
        return jsonify(error="A conversation participant id is required."), 400

    if peer_id == user.id:
        return jsonify(error="You cannot start a conversation with yourself."), 400

    peer = db.session.get(User, peer_id)
    if not peer or peer.status != "active" or peer.role not in {"client", "therapist"}:
        return jsonify(error="Participant not found."), 404

    if user.role == "client" and peer.role == "client":
        client_id, therapist_id = min(user.id, peer.id), max(user.id, peer.id)
        conv_type = "peer"
        appt = None
    elif {user.role, peer.role} == {"client", "therapist"}:
        client_id, therapist_id = (user.id, peer.id) if user.role == "client" else (peer.id, user.id)
        if peer.role == "therapist" and not TherapistProfile.query.filter_by(user_id=peer.id, is_listed=True).first():
            return jsonify(error="Therapist is unavailable."), 404
        appt = _latest_active_appointment(client_id, therapist_id)
        conv_type = "session" if appt else "peer"
    else:
        return jsonify(error="Conversations between therapists are not supported."), 400

    conversation = Conversation.query.filter_by(client_id=client_id, therapist_id=therapist_id).first()
    if not conversation:
        conversation = Conversation(
            client_id=client_id,
            therapist_id=therapist_id,
            conversation_type=conv_type,
            appointment_id=appt.id if appt else None,
        )
        db.session.add(conversation)
        db.session.commit()
    elif appt and (conversation.conversation_type != "session" or conversation.appointment_id is None):
        conversation.conversation_type = "session"
        conversation.appointment_id = appt.id
        db.session.commit()

    return jsonify(
        id=conversation.id,
        client_id=client_id,
        therapist_id=therapist_id,
        category="session" if conversation.conversation_type == "session" else "normal",
    ), 201


def _session_access_allowed(conversation):
    if conversation.conversation_type != "session" and conversation.appointment_id is None:
        return True
    appt = conversation.appointment or _latest_active_appointment(conversation.client_id, conversation.therapist_id)
    is_active_now, _, _, _ = session_window_state(appt)
    is_confirmed = bool(appt and (appt.status or "").lower() == "confirmed")
    return is_confirmed and (is_active_now or _demo_unlock_requested())


@chat_bp.get("/<int:conversation_id>/messages")
@role_required("client", "therapist")
def fetch_messages(conversation_id):
    conversation = db.session.get(Conversation, conversation_id)
    if not is_participant(conversation, current_user().id):
        return jsonify(error="Conversation not found."), 404
    if not _session_access_allowed(conversation):
        return jsonify(error="This session chat is only available during your confirmed appointment time."), 403
    try:
        limit = min(max(int(request.args.get("limit", 50)), 1), 100)
        before = int(request.args["before"]) if "before" in request.args else None
    except ValueError:
        return jsonify(error="Invalid pagination parameters."), 400
    query = Message.query.filter_by(conversation_id=conversation_id)
    if before:
        query = query.filter(Message.id < before)
    items = query.order_by(Message.id.desc()).limit(limit).all()
    return jsonify(messages=[message_json(m) for m in reversed(items)])


@chat_bp.post("/<int:conversation_id>/messages")
@csrf_required
@role_required("client", "therapist")
def send_message(conversation_id):
    user = current_user()
    conversation = db.session.get(Conversation, conversation_id)
    if not is_participant(conversation, user.id):
        return jsonify(error="Conversation not found."), 404
    if not _session_access_allowed(conversation):
        return jsonify(error="This session chat is only available during your confirmed appointment time."), 403
    body = str((request.get_json(silent=True) or {}).get("body", "")).strip()
    if not body or len(body) > 5000:
        return jsonify(error="Message must contain 1 to 5000 characters."), 400
    message = Message(conversation_id=conversation_id, sender_id=user.id, body=body)
    db.session.add(message)
    db.session.commit()
    return jsonify(message=message_json(message)), 201
