from datetime import date, timedelta
from flask import Blueprint, render_template
from models import Appointment
from auth_helpers import current_user, role_required

therapist_bp = Blueprint("therapist", __name__)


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

    with get_db() as db:
        rows = db.execute(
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


@therapist_bp.route("/therapist/bookings")
@role_required("therapist")
def therapist_bookings():
    user = current_user()
    items = Appointment.query.filter_by(therapist_id=user.id).order_by(Appointment.scheduled_at.desc()).all()
    bookings = _format_rows(items)
    page_user = {"name": user.name, "display_name": user.name, "role": "Therapist"}
    return render_template(
        "Bookings.html",
        role="therapist",
        active_tab="bookings",
        active_page="bookings",
        page_title="Bookings",
        page_subtitle="Accept or decline incoming session requests",
        bookings=bookings,
        user=page_user,
    )


@therapist_bp.route("/therapist/sessions")
@role_required("therapist")
def therapist_sessions():
    user = current_user()
    items = (
        Appointment.query
        .filter_by(therapist_id=user.id)
        .filter(Appointment.status.in_(["Confirmed", "Pending"]))
        .order_by(Appointment.scheduled_at.asc())
        .all()
    )
    bookings = _format_rows(items)
    page_user = {"name": user.name, "display_name": user.name, "role": "Therapist"}
    return render_template(
        "Bookings.html",
        role="therapist",
        active_tab="sessions",
        active_page="sessions",
        page_title="My Sessions",
        page_subtitle="Active and upcoming therapy sessions",
        bookings=bookings,
        user=page_user,
    )


@therapist_bp.route("/therapist/history")
@role_required("therapist")
def therapist_history():
    user = current_user()
    items = (
        Appointment.query
        .filter_by(therapist_id=user.id)
        .filter(Appointment.status.in_(["Completed", "Cancelled"]))
        .order_by(Appointment.scheduled_at.desc())
        .all()
    )
    bookings = _format_rows(items)
    page_user = {"name": user.name, "display_name": user.name, "role": "Therapist"}
    return render_template(
        "Bookings.html",
        role="therapist",
        active_tab="history",
        active_page="history",
        page_title="Session History",
        page_subtitle="Past completed and cancelled sessions",
        bookings=bookings,
        user=page_user,
    )


@therapist_bp.route("/therapist/clients")
@role_required("therapist")
def therapist_clients():
    user = current_user()
    items = Appointment.query.filter_by(therapist_id=user.id).order_by(Appointment.scheduled_at.desc()).all()
    clients_map = {}
    for item in items:
        key = item.client_id or item.client_email
        if key not in clients_map:
            clients_map[key] = {
                "name": item.client_name,
                "email": item.client_email,
                "sessions": 0,
                "latest_date": item.date,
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


@therapist_bp.route("/therapist/appointments")
@role_required("therapist")
def therapist_appointments():
    user = current_user()
    items = Appointment.query.filter_by(therapist_id=user.id).order_by(Appointment.scheduled_at).all()
    appointments = _format_rows(items)
    stats = {
        "upcoming": sum(1 for item in items if item.status.lower() == "confirmed" and item.date >= date.today().isoformat()),
        "pending": sum(1 for item in items if item.status.lower() == "pending"),
        "active_users": len({item.client_id for item in items if item.client_id and item.status.lower() != "cancelled"}),
        "next_session": next((item.time for item in items if item.status.lower() == "confirmed" and item.date >= date.today().isoformat()), "—"),
    }
    page_user = {"name": user.name, "display_name": user.name, "role": "Therapist"}
    return render_template(
        "Appointments.html",
        role="therapist",
        active_tab="appointments",
        active_page="appointments",
        appointments=appointments,
        stats=stats,
        user=page_user,
    )


def appointment_row(item):
    return {
        "id": item.id,
        "client": item.client_name,
        "therapist": item.therapist_name,
        "client_email": item.client_email,
        "date": item.date,
        "time": item.time,
        "session_type": item.session_type,
        "status": item.status,
        "notes": item.notes or "",
    }
