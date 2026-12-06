from flask import Blueprint, render_template, request

from auth_helpers import account_display, account_required, current_user
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from database import database_status
import appointment_times
from appointment_times import TIME_SLOTS, appointment_summary
from extensions import db
from models.account import Appointment
from profiles import saved_profile
from models.user import User
from routes.chat_routes import render_chat

client_bp = Blueprint("client", __name__)


def client_appointment_query(account):
    return select(Appointment).where(
        Appointment.client_id == account.id, Appointment.therapist_id.is_not(None),
    ).order_by(Appointment.date.desc(), Appointment.id.desc())


def listed_therapists():
    try:
        return db.session.execute(select(User.id, User.name).where(
            User.role == "therapist", User.status == "active",
        ).order_by(User.name, User.id)).all()
    except DBAPIError as error:
        _, status = database_status(error)
        db.session.rollback()
        if status == 503:
            return None
        raise



@client_bp.get("/")
def landing_page():
    return render_template("starter.html")


@client_bp.get("/client")
@account_required("client")
def client_dashboard():
    account = current_user()
    profile = saved_profile(account)
    appointments = db.session.scalars(client_appointment_query(account).limit(3))
    return render_template(
        "index.html", role="client", active_tab="dashboard", active_page="dashboard",
        user=account_display(account, profile["name"]),
        appointments=[appointment_summary(row) for row in appointments],
    )


@client_bp.get("/search-therapist")
def search_therapist():
    account = current_user()
    if account is not None and account.status != "active":
        account = None
    role = account.role if account else None
    user = account_display(account) if account else None
    therapists = listed_therapists()
    unavailable = therapists is None
    return render_template(
        "search-therapist.html", therapists=therapists or [], directory_unavailable=unavailable,
        role=role, active_tab="search", user=user,
    ), 503 if unavailable else 200


@client_bp.get("/schedule")
@account_required("client")
def client_schedule():
    account = current_user()
    rows = db.session.scalars(client_appointment_query(account))
    appointments = [{**appointment_summary(row), "date": row.date} for row in rows]
    return render_template(
        "schedule.html", role="client", active_tab="schedule",
        user=account_display(account, saved_profile(account)["name"]),
        therapists=listed_therapists() or [], preferred_therapist=request.args.get("therapist", type=int),
        time_slots=TIME_SLOTS, earliest_date=appointment_times.booking_now().date().isoformat(), appointments=appointments,
    )


@client_bp.get("/chats")
@account_required("client")
def client_chats():
    return render_chat()


@client_bp.get("/client/therapist-profile", endpoint="therapist_profile", defaults={"title": "Therapist Profile"})
@client_bp.get("/client/reports", endpoint="reports", defaults={"title": "Reports"})
@client_bp.get("/client/settings/privacy", endpoint="privacy", defaults={"title": "Privacy"})
@account_required("client")
def client_placeholder(title):
    return render_template(
        "feature-placeholder.html", role="client", user=account_display(current_user()), feature_title=title,
    )
