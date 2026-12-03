from datetime import date, timedelta
from flask import Blueprint, render_template, redirect, jsonify, request, abort
from auth_helpers import csrf_required, current_user, login_required, role_required
from daily_prompts import DAILY_QUESTIONS, DAILY_REMINDERS
from extensions import db
from models import Appointment, Conversation, DailyReflection, TherapistProfile, User
from session_helpers import (
    allowed_session_types_for,
    ensure_meeting_link,
    is_video_session,
    session_window_state,
    therapist_has_office,
)

client_bp = Blueprint("client", __name__)


def _parse_client_date(raw_date):
    if raw_date:
        try:
            parsed = date.fromisoformat(str(raw_date).strip())
            if abs((parsed - date.today()).days) <= 1:
                return parsed
        except ValueError:
            pass
    return date.today()


def _prompts_for_date(target_date):
    day_index = (target_date - date(1970, 1, 1)).days
    return (
        DAILY_REMINDERS[day_index % len(DAILY_REMINDERS)],
        DAILY_QUESTIONS[day_index % len(DAILY_QUESTIONS)],
    )


def _client_page_user():
    user_record = current_user()
    if user_record and user_record.status == "active":
        return {"id": user_record.id, "name": user_record.name, "display_name": user_record.name, "role": user_record.role.capitalize()}
    return {"id": None, "name": "Guest", "display_name": "Guest", "role": "Client"}


@client_bp.route("/client")
def client_dashboard():
    from app import display_appointment_date
    user_record = current_user()
    upcoming = None
    reflections_by_date = {}
    today = date.today()
    daily_reminder, daily_question = _prompts_for_date(today)

    if user_record and user_record.status == "active":
        recent_dates = [
            (today - timedelta(days=1)).isoformat(),
            today.isoformat(),
            (today + timedelta(days=1)).isoformat(),
        ]
        for item in DailyReflection.query.filter(
            DailyReflection.user_id == user_record.id,
            DailyReflection.reflection_date.in_(recent_dates),
        ).all():
            reflections_by_date[item.reflection_date] = item.answer

        if user_record.role == "client":
            next_item = (
                Appointment.query
                .filter(
                    Appointment.client_id == user_record.id,
                    db.func.lower(Appointment.status).in_(["pending", "confirmed"]),
                    Appointment.date >= today.isoformat(),
                )
                .order_by(Appointment.scheduled_at.asc())
                .first()
            )
            if next_item:
                upcoming = {
                    "id": next_item.id,
                    "display_date": display_appointment_date(next_item.date),
                    "time": next_item.time,
                    "therapist": next_item.therapist_name,
                    "session_type": next_item.session_type,
                    "video_url": f"/sessions/{next_item.id}/video" if (is_video_session(next_item) and next_item.status.lower() == "confirmed") else None,
                }
    return render_template(
        "client-dashboard.html",
        role="client",
        active_tab="dashboard",
        active_page="dashboard",
        upcoming=upcoming,
        daily_reminder=daily_reminder,
        daily_question=daily_question,
        todays_answer=reflections_by_date.get(today.isoformat(), ""),
        daily_reminders=DAILY_REMINDERS,
        daily_questions=DAILY_QUESTIONS,
        reflections_by_date=reflections_by_date,
        user=_client_page_user(),
    )


@client_bp.post("/api/daily-reflection")
@csrf_required
@login_required
def save_daily_reflection():
    user_record = current_user()
    payload = request.get_json(silent=True) or {}
    answer = str(payload.get("answer", "")).strip()
    if not answer or len(answer) > 1000:
        return jsonify(error="Please enter an answer between 1 and 1000 characters."), 400

    target_date = _parse_client_date(payload.get("local_date"))
    target_iso = target_date.isoformat()
    _, question = _prompts_for_date(target_date)
    reflection = DailyReflection.query.filter_by(
        user_id=user_record.id,
        reflection_date=target_iso,
    ).first()
    if reflection:
        reflection.answer = answer
        reflection.question = question
    else:
        reflection = DailyReflection(
            user_id=user_record.id,
            reflection_date=target_iso,
            question=question,
            answer=answer,
        )
        db.session.add(reflection)
    db.session.commit()
    return jsonify(reflection={"date": reflection.reflection_date, "question": reflection.question, "answer": reflection.answer})

@client_bp.route("/search-therapist")
def search_therapist():
    therapists = listed_therapists()
    return render_template(
        "search-therapist.html",
        role="client",
        active_tab="search",
        active_page="search",
        therapists=therapists,
        user=_client_page_user(),
    )


def listed_therapists():
    profiles = (TherapistProfile.query.join(User).filter(
        TherapistProfile.is_listed.is_(True), User.role == "therapist", User.status == "active"
    ).order_by(User.name.asc()).all())
    items = [
        {
            "id": p.user.id,
            "name": p.user.name,
            "email": p.user.email,
            "title": p.practice_name or "Therapist",
            "bio": p.bio or "",
            "specialties": [s.strip() for s in (p.specialties or "").split(",") if s.strip()],
            "languages": p.languages or "",
            "location": p.location or "",
            "session_fee": float(p.session_fee) if p.session_fee is not None else None,
            "is_online": p.user.is_online,
            "status_label": "Online" if p.user.is_online else "Offline",
            "allowed_session_types": allowed_session_types_for(p),
            "has_office": therapist_has_office(p),
        }
        for p in profiles
    ]
    items.sort(key=lambda t: (0 if t["is_online"] else 1, t["name"].lower()))
    return items


@client_bp.get("/api/therapists")
def therapist_directory_api():
    return jsonify(therapists=listed_therapists())

@client_bp.route("/schedule")
@role_required("client")
def client_schedule():
    therapist_id = request.args.get("therapist_id", type=int)
    base_query = TherapistProfile.query.join(User).filter(
        TherapistProfile.is_listed.is_(True),
        User.role == "therapist",
        User.status == "active",
    )
    if therapist_id:
        therapist = base_query.filter(TherapistProfile.user_id == therapist_id).first()
        if not therapist:
            abort(404)
    else:
        therapist = base_query.order_by(User.name.asc()).first()
        if not therapist:
            return redirect("/search-therapist")
    user = current_user()
    return render_template(
        "schedule.html",
        role="client",
        active_tab="appointments",
        active_page="appointments",
        therapist=therapist,
        allowed_session_types=allowed_session_types_for(therapist),
        has_office=therapist_has_office(therapist),
        user={"name": user.name, "display_name": user.name, "role": "Client"},
    )

@client_bp.route("/sessions")
@role_required("client")
def client_sessions():
    from app import display_appointment_date
    user = current_user()
    items = (
        Appointment.query
        .filter_by(client_id=user.id)
        .order_by(Appointment.scheduled_at.asc(), Appointment.id.desc())
        .all()
    )
    upcoming_sessions = []
    past_sessions = []

    for item in items:
        status_title = (item.status or "Pending").capitalize()
        status_lower = status_title.lower()
        is_video = is_video_session(item)
        is_chat = (item.session_type or "").strip().lower() == "chat"
        is_active_now, window_state, _, _ = session_window_state(item)

        conv = Conversation.query.filter_by(client_id=user.id, therapist_id=item.therapist_id).first()
        can_join_video = is_video and status_lower == "confirmed" and is_active_now
        can_open_chat = bool(conv) and status_lower == "confirmed" and is_active_now

        if status_lower == "pending":
            hint = "Awaiting therapist confirmation"
        elif status_lower == "confirmed" and window_state == "upcoming":
            hint = "Session room opens 10 minutes before start"
        elif status_lower == "confirmed" and window_state == "ended":
            hint = "Session window ended"
        elif status_lower == "confirmed" and not is_video and not is_chat:
            hint = "Confirmed in-person session"
        else:
            hint = ""

        entry = {
            "id": item.id,
            "therapist_name": item.therapist_name or "Assigned Therapist",
            "display_date": display_appointment_date(item.date),
            "raw_date": item.date,
            "time": item.time or "—",
            "duration_minutes": item.duration_minutes or 50,
            "session_type": item.session_type or "Video Call",
            "status": status_title,
            "notes": item.notes or "",
            "is_video": is_video,
            "can_join_video": can_join_video,
            "can_open_chat": can_open_chat,
            "video_url": f"/sessions/{item.id}/video" if can_join_video else None,
            "chat_url": f"/chats?conversation_id={conv.id}" if can_open_chat else None,
            "can_cancel": status_lower in {"pending", "confirmed"} and window_state != "ended",
            "hint": hint,
            "window_state": window_state,
        }
        if status_lower in {"pending", "confirmed"} and window_state != "ended":
            upcoming_sessions.append(entry)
        else:
            past_sessions.append(entry)

    return render_template(
        "client-sessions.html",
        role="client",
        active_tab="sessions",
        active_page="sessions",
        upcoming_sessions=upcoming_sessions,
        past_sessions=past_sessions,
        user={"id": user.id, "name": user.name, "display_name": user.name, "role": "Client"},
    )


@client_bp.route("/chats")
@role_required("client", "therapist")
def client_chats():
    user = current_user()
    return render_template(
        "chats.html",
        role=user.role,
        active_tab="messages",
        active_page="messages",
        user={"id": user.id, "name": user.name, "display_name": user.name, "role": user.role.capitalize()},
    )


@client_bp.route("/sessions/<int:booking_id>/video")
@role_required("client", "therapist")
def video_session_room(booking_id):
    from app import display_appointment_date
    user = current_user()
    item = db.session.get(Appointment, booking_id)
    if not item:
        abort(404)
    if user.id not in {item.client_id, item.therapist_id}:
        abort(403)
    if not is_video_session(item):
        return redirect("/chats")

    is_confirmed = (item.status or "").lower() == "confirmed"
    if is_confirmed and not item.meeting_link:
        ensure_meeting_link(item)
        db.session.commit()

    demo_unlock = request.args.get("demo") == "1"
    is_active_now, state, _, _ = session_window_state(item)
    can_join = is_confirmed and (is_active_now or demo_unlock)
    peer_name = item.therapist_name if user.id == item.client_id else item.client_name

    return render_template(
        "video-session.html",
        role=user.role,
        active_tab="messages",
        active_page="video",
        booking=item,
        display_date=display_appointment_date(item.date),
        peer_name=peer_name,
        can_join=can_join,
        is_confirmed=is_confirmed,
        window_state=state,
        demo_unlock=demo_unlock,
        user={"id": user.id, "name": user.name, "display_name": user.name, "role": user.role.capitalize()},
    )
