from datetime import timedelta

from flask import Blueprint, render_template

from auth_helpers import account_display, account_required, current_user
from sqlalchemy import select

import appointment_times
from appointment_times import appointment_sort_key, display_appointment_date
from extensions import db
from models.account import Appointment
from profiles import saved_profile
from routes.chat_routes import render_chat

therapist_bp = Blueprint("therapist", __name__)


def assigned_appointments(account):
    rows = db.session.scalars(select(Appointment).where(
        Appointment.therapist_id == account.id, Appointment.client_id.is_not(None),
    ))
    return sorted(
        (
            {**{column.key: getattr(row, column.key) for column in Appointment.__table__.columns},
             "display_date": display_appointment_date(row.date),
             "sort_key": appointment_sort_key(row.date, row.time)}
            for row in rows
        ),
        key=lambda row: row["sort_key"],
    )


def upcoming_appointments(appointments, now):
    cutoff = now.timestamp()
    return [
        row for row in appointments
        if row["status"] == "Confirmed" and row["sort_key"] >= cutoff
    ]


@therapist_bp.get("/therapist")
@account_required("therapist")
def therapist_home():
    account = current_user()
    now = appointment_times.booking_now()
    today = now.date()
    week_start = today - timedelta(days=today.weekday())
    week = [week_start + timedelta(days=offset) for offset in range(7)]
    calendar_days = [
        {"day": day.strftime("%a"), "date": day.day, "active": day == today}
        for day in week
    ]
    upcoming = next(iter(upcoming_appointments(assigned_appointments(account), now)), None)
    return render_template(
        "index.html", role="therapist", active_tab="dashboard",
        user=account_display(account, saved_profile(account)["name"]), calendar_days=calendar_days,
        upcoming=upcoming, upcoming_date=upcoming["display_date"] if upcoming else None,
    )


@therapist_bp.get("/therapist/bookings")
@account_required("therapist")
def therapist_bookings():
    account = current_user()
    return render_template(
        "bookings.html", role="therapist", active_page="bookings",
        bookings=assigned_appointments(account), user=account_display(account),
    )


@therapist_bp.get("/therapist/appointments")
@account_required("therapist")
def therapist_appointments():
    account = current_user()
    appointments = assigned_appointments(account)
    upcoming = upcoming_appointments(appointments, appointment_times.booking_now())
    stats = {
        "upcoming": len(upcoming),
        "pending": sum(row["status"] == "Pending" for row in appointments),
        "active_users": len({row["client_id"] for row in appointments if row["status"] != "Cancelled"}),
        "next_session": upcoming[0]["time"] if upcoming else "—",
    }
    return render_template(
        "appointments.html", role="therapist", active_page="appointments",
        appointments=appointments, stats=stats, user=account_display(account),
    )


@therapist_bp.get("/therapist/clients")
@account_required("therapist")
def clients():
    account = current_user()
    clients_by_id = {}
    for appointment in reversed(assigned_appointments(account)):
        client = clients_by_id.setdefault(appointment["client_id"], {
            "name": appointment["client"],
            "date": appointment["display_date"],
            "time": appointment["time"],
            "status": appointment["status"],
            "appointment_count": 0,
        })
        client["appointment_count"] += 1
    return render_template(
        "therapist-clients.html", role="therapist", user=account_display(account),
        clients=clients_by_id.values(),
    )


@therapist_bp.get("/therapist/chats")
@account_required("therapist")
def chat():
    return render_chat()


@therapist_bp.get("/therapist/availability", endpoint="availability", defaults={"title": "Availability"})
@therapist_bp.get("/therapist/verification", endpoint="verification_status", defaults={"title": "Verification Status"})
@therapist_bp.get("/therapist/reports", endpoint="reports", defaults={"title": "Reports"})
@therapist_bp.get("/therapist/settings/privacy", endpoint="privacy", defaults={"title": "Privacy"})
@account_required("therapist")
def therapist_placeholder(title):
    return render_template(
        "feature-placeholder.html", role="therapist", user=account_display(current_user()), feature_title=title,
    )
