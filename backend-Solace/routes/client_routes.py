from datetime import date

from flask import Blueprint, redirect, render_template, request, url_for

from auth_helpers import account_display, account_required, current_user
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from database import database_status
from appointment_times import TIME_SLOTS, display_appointment_date
from extensions import db
from models.account import Appointment
from profiles import saved_profile
from models.user import User

client_bp = Blueprint("client", __name__)


def listed_therapists():
    try:
        return db.session.execute(select(User.id, User.name).where(
            User.role == "therapist", User.status == "active",
        ).order_by(User.name, User.id)).all()
    except DBAPIError as error:
        _, status = database_status(error)
        db.session.rollback()
        if status == 503:
            return []
        raise



@client_bp.get("/")
def landing_page():
    return render_template("starter.html")


@client_bp.get("/client")
@account_required("client")
def client_dashboard():
    account = current_user()
    profile = saved_profile(account)
    return render_template(
        "index.html", role="client", active_tab="dashboard", active_page="dashboard",
        user=account_display(account, profile["name"]),
    )


@client_bp.get("/search-therapist")
def search_therapist():
    account = current_user()
    if account is not None and account.status != "active":
        account = None
    return render_template(
        "search-therapist.html", therapists=listed_therapists(),
        role=account.role if account else None, active_tab="search",
        user=account_display(account) if account else None,
    )


@client_bp.get("/schedule")
@account_required("client")
def client_schedule():
    account = current_user()
    rows = db.session.scalars(select(Appointment).where(
        Appointment.client_id == account.id, Appointment.therapist_id.is_not(None),
    ).order_by(Appointment.date.desc(), Appointment.id.desc()))
    appointments = [
        {"therapist": row.therapist, "display_date": display_appointment_date(row.date),
         "time": row.time, "status": row.status}
        for row in rows
    ]
    return render_template(
        "schedule.html", role="client", active_tab="schedule",
        user=account_display(account, saved_profile(account)["name"]),
        therapists=listed_therapists(), preferred_therapist=request.args.get("therapist", type=int),
        time_slots=TIME_SLOTS, earliest_date=date.today().isoformat(), appointments=appointments,
    )


@client_bp.get("/chats")
@account_required("client")
def client_chats():
    return redirect(url_for("client.client_dashboard"))
