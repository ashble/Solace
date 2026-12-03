from datetime import date, timedelta
from flask import Blueprint, abort, redirect, render_template, request, url_for
from extensions import db
from models import Appointment, Conversation
from auth_helpers import current_user, role_required
from session_helpers import is_video_session, session_window_state

therapist_bp = Blueprint("therapist", __name__)


def _client_display_name(item):
    if item.client_name:
        return item.client_name
    if item.client_id:
        return f"Client #{item.client_id}"
    return "Client"


def next_appointment(therapist_id):
    from app import display_appointment_date
    item = (
        Appointment.query
        .filter_by(therapist_id=therapist_id, status="Confirmed")
        .filter(Appointment.date >= date.today().isoformat())
        .order_by(Appointment.scheduled_at)
        .first()
    )
    if not item:
        return None
    row = appointment_row(item)
    row["display_date"] = display_appointment_date(row["date"])
    return row


@therapist_bp.route("/therapist")
@role_required("therapist")
def therapist_dashboard():
    from app import get_db, display_appointment_date

    user_record = current_user()
    today = date.today()

    calendar_days = [
        {
            "day": (today + timedelta(days=o)).strftime("%a"),
            "date": (today + timedelta(days=o)).day,
            "iso": (today + timedelta(days=o)).isoformat(),
            "active": o == 0,
        }
        for o in range(-3, 11)
    ]

    status_map = {"Confirmed": "Approved", "Pending": "Pending"}

    with get_db() as db_conn:
        rows = db_conn.execute(
            "SELECT * FROM appointments WHERE therapist_id = ? ORDER BY created_at DESC LIMIT 3",
            (user_record.id,),
        ).fetchall()

    notifications = [
        {
            "id": row["client"],
            "duration": f"{display_appointment_date(row['date'])}, {row['time']}",
            "status": status_map.get(row["status"], "In Progress"),
        }
        for row in rows
    ]

    user = {"name": user_record.name, "display_name": user_record.name, "role": "Therapist"}

    return render_template(
        "therapist-dashboard.html",
        role="therapist",
        active_tab="dashboard",
        user=user,
        upcoming=next_appointment(user_record.id),
        calendar_days=calendar_days,
        notifications=notifications,
    )


def _format_rows(items):
    from app import display_appointment_date, appointment_sort_key
    rows = [appointment_row(item) for item in items]
    for row in rows:
        row["display_date"] = display_appointment_date(row["date"])
        row["sort_key"] = appointment_sort_key(row["date"], row["time"])
    return rows


@therapist_bp.route("/therapist/settings")
@role_required("therapist")
def therapist_settings():
    from app import render_settings_page
    return render_settings_page("therapist")


@therapist_bp.route("/therapist/bookings")
@role_required("therapist")
def therapist_bookings():
    return redirect(url_for("therapist.therapist_appointments", tab="requests"))


@therapist_bp.route("/therapist/sessions")
@role_required("therapist")
def therapist_sessions():
    return redirect(url_for("therapist.therapist_appointments", tab="upcoming"))


@therapist_bp.route("/therapist/history")
@role_required("therapist")
def therapist_history():
    return redirect(url_for("therapist.therapist_appointments", tab="history"))


@therapist_bp.route("/therapist/schedule")
@role_required("therapist")
def therapist_schedule():
    return redirect(url_for("therapist.therapist_appointments", schedule="1"))


@therapist_bp.route("/therapist/clients")
@role_required("therapist")
def therapist_clients():
    from app import display_appointment_date
    user = current_user()
    items = Appointment.query.filter_by(therapist_id=user.id).order_by(Appointment.scheduled_at.desc(), Appointment.id.desc()).all()
    clients_map = {}
    for item in items:
        display_name = _client_display_name(item)
        key = item.client_id if item.client_id is not None else display_name
        if key not in clients_map:
            clients_map[key] = {
                "client_id": item.client_id,
                "name": display_name,
                "sessions": 0,
                "latest_date": display_appointment_date(item.date),
                "latest_time": item.time,
                "latest_status": item.status,
            }
        clients_map[key]["sessions"] += 1
    page_user = {"name": user.name, "display_name": user.name, "role": "Therapist"}
    return render_template(
        "therapist-clients.html",
        role="therapist",
        active_tab="clients",
        active_page="clients",
        clients=list(clients_map.values()),
        user=page_user,
    )


@therapist_bp.route("/therapist/chat/<int:client_id>")
@role_required("therapist")
def open_client_chat(client_id):
    user = current_user()
    has_appt = Appointment.query.filter_by(therapist_id=user.id, client_id=client_id).first()
    conv = Conversation.query.filter_by(client_id=client_id, therapist_id=user.id).first()
    if not has_appt and not conv:
        abort(403)

    active_appt = (
        Appointment.query
        .filter(
            Appointment.client_id == client_id,
            Appointment.therapist_id == user.id,
            db.func.lower(Appointment.status).notin_(["cancelled", "declined"]),
        )
        .order_by(Appointment.scheduled_at.desc(), Appointment.id.desc())
        .first()
    )

    if not conv:
        conv = Conversation(
            client_id=client_id,
            therapist_id=user.id,
            conversation_type="session" if active_appt else "peer",
            appointment_id=active_appt.id if active_appt else None,
        )
        db.session.add(conv)
        db.session.commit()
    elif active_appt and (conv.conversation_type != "session" or conv.appointment_id is None):
        conv.conversation_type = "session"
        conv.appointment_id = active_appt.id
        db.session.commit()

    return redirect(f"/chats?conversation_id={conv.id}")


@therapist_bp.route("/therapist/appointments")
@role_required("therapist")
def therapist_appointments():
    user = current_user()
    requested_tab = str(request.args.get("tab", "requests")).strip().lower()
    initial_tab = requested_tab if requested_tab in {"requests", "upcoming", "history"} else "requests"

    items = Appointment.query.filter_by(therapist_id=user.id).order_by(Appointment.scheduled_at.asc(), Appointment.id.asc()).all()
    appointments = _format_rows(items)
    today_iso = date.today().isoformat()
    stats = {
        "upcoming": sum(1 for item in items if (item.status or "").lower() == "confirmed"),
        "pending": sum(1 for item in items if (item.status or "").lower() == "pending"),
        "active_users": len({item.client_id for item in items if item.client_id and (item.status or "").lower() not in {"cancelled", "declined"}}),
        "next_session": next(
            (item.time for item in items if (item.status or "").lower() == "confirmed" and item.date >= today_iso),
            "—",
        ),
    }
    page_user = {"name": user.name, "display_name": user.name, "role": "Therapist"}
    return render_template(
        "Appointments.html",
        role="therapist",
        active_tab="appointments",
        active_page="appointments",
        initial_tab=initial_tab,
        open_schedule=(request.args.get("schedule") == "1"),
        therapist_id=user.id,
        appointments=appointments,
        stats=stats,
        user=page_user,
    )


def appointment_row(item):
    status = item.status or "Pending"
    status_lower = status.lower()
    is_video = is_video_session(item)
    is_confirmed = status_lower == "confirmed"
    is_active_now, window_state, _, _ = session_window_state(item)

    can_join_video = bool(is_confirmed and is_video and is_active_now)
    video_url = f"/sessions/{item.id}/video" if (is_confirmed and is_video) else None
    if not is_video:
        video_note = ""
    elif not is_confirmed:
        video_note = "Available once confirmed"
    elif is_active_now:
        video_note = "Video room open"
    elif window_state == "ended":
        video_note = "Session window ended"
    else:
        video_note = "Opens 10 min before session"

    if status_lower == "pending":
        bucket = "requests"
    elif status_lower == "confirmed":
        bucket = "upcoming"
    else:
        bucket = "history"

    return {
        "id": item.id,
        "client_id": item.client_id,
        "client": _client_display_name(item),
        "therapist": item.therapist_name,
        "date": item.date,
        "time": item.time,
        "session_type": item.session_type,
        "status": status,
        "bucket": bucket,
        "notes": item.notes or "",
        "is_video": is_video,
        "can_join_video": can_join_video,
        "video_url": video_url,
        "video_window_state": window_state,
        "video_note": video_note,
    }
