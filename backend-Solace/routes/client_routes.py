from flask import Blueprint, render_template, redirect, jsonify, request, abort
from auth_helpers import current_user, role_required
from models import TherapistProfile, User

client_bp = Blueprint("client", __name__)

@client_bp.route("/client")
def client_dashboard():
    user = {"name": "Binibirocha", "display_name": "User, name", "role": "Client"}
    return render_template(
        "client-dashboard.html", role="client", active_tab="dashboard", active_page="dashboard", user=user)

@client_bp.route("/search-therapist")
def search_therapist():
    therapists = listed_therapists()
    user = {"name": "Binibirocha", "display_name": "User, name", "role": "Client"}
    return render_template("search-therapist.html", therapists=therapists, user=user)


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
