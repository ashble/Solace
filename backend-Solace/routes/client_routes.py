from datetime import date
from flask import Blueprint, render_template, redirect, jsonify, request, abort
from auth_helpers import current_user, role_required
from extensions import db
from models import Appointment, TherapistProfile, User

client_bp = Blueprint("client", __name__)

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
    if user_record and user_record.status == "active" and user_record.role == "client":
        next_item = (
            Appointment.query
            .filter(
                Appointment.client_id == user_record.id,
                db.func.lower(Appointment.status).in_(["pending", "confirmed"]),
                Appointment.date >= date.today().isoformat(),
            )
            .order_by(Appointment.scheduled_at.asc())
            .first()
        )
        if next_item:
            upcoming = {
                "display_date": display_appointment_date(next_item.date),
                "time": next_item.time,
                "therapist": next_item.therapist_name,
            }
    return render_template(
        "client-dashboard.html",
        role="client",
        active_tab="dashboard",
        active_page="dashboard",
        upcoming=upcoming,
        user=_client_page_user(),
    )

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
    return [{"id": p.user.id, "name": p.user.name, "email": p.user.email,
             "title": p.practice_name or "Therapist", "bio": p.bio or "",
             "specialties": [s.strip() for s in (p.specialties or "").split(",") if s.strip()],
             "languages": p.languages or "", "location": p.location or "",
             "session_fee": float(p.session_fee) if p.session_fee is not None else None}
            for p in profiles]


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
        user={"name": user.name, "display_name": user.name, "role": "Client"},
    )

@client_bp.route("/chats")
@role_required("client")
def client_chats():
    user = current_user()
    return render_template(
        "chats.html",
        role="client",
        active_tab="messages",
        active_page="messages",
        user={"id": user.id, "name": user.name, "display_name": user.name, "role": "Client"},
    )
