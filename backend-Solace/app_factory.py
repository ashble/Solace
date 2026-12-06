import json
import os
from datetime import date, timedelta
from pathlib import Path

from alembic.script import ScriptDirectory
from werkzeug.exceptions import NotFound
from werkzeug.security import safe_join

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import DBAPIError, IntegrityError

import appointment_times
from appointment_times import TIME_SLOTS, appointment_start, appointment_summary
from auth_helpers import account_display, account_required, csrf_required, csrf_token, current_user, dashboard_url
from config import database_config
from database import database_at_migration_heads, database_status, unique_conflict
from extensions import db, migrate
from models.account import AccountProfile, Appointment
from models.user import User
from profiles import PROFILE_DEFAULTS, saved_profile

from flask import (
    Flask,
    current_app,
    jsonify,
    render_template,
    request,
    session,
)

# ==========================================
# 1. DIRECTORY SETUP & APP CONFIG
# ==========================================

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.abspath(
    os.path.join(CURRENT_DIR, "..", "frontend-Solace")
)

MIGRATIONS_DIR = os.path.join(CURRENT_DIR, "migrations")


class SolaceApp(Flask):
    def send_static_file(self, filename):
        root = Path(self.static_folder)
        joined = safe_join(str(root), filename)
        try:
            # Werkzeug rejects traversal. Also reject links that leave the static tree.
            if joined is None or not Path(joined).resolve().is_relative_to(root):
                raise NotFound()
        except (OSError, RuntimeError, ValueError):
            raise NotFound() from None
        return super().send_static_file(filename)


def frontend_directory(name):
    frontend = Path(FRONTEND_DIR).resolve()
    directory = frontend / name
    if not directory.is_dir() or directory.resolve() != directory:
        raise RuntimeError(f"Required frontend directory is missing or unsafe: frontend-Solace/{name}")
    return str(directory)


def health_live():
    return jsonify(status="ok"), 200, {"Cache-Control": "no-store"}


def health_ready():
    ready = database_at_migration_heads(current_app.config["EXPECTED_MIGRATION_HEADS"])
    return jsonify(status="ready" if ready else "not ready"), 200 if ready else 503, {
        "Cache-Control": "no-store",
    }


def handle_database_error(error):
    message, status = database_status(error)
    db.session.rollback()
    if request.path.startswith("/api/"):
        return jsonify(error=message), status
    return render_template("account-unavailable.html", error=message), status


def prevent_account_response_caching(response):
    if "user_id" in session or request.blueprint == "auth" or request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# ==========================================
# 3. STATIC ASSET SERVERS
# ==========================================

def serve_css(subpath=None):
    return current_app.send_static_file("css/styles.css")


def serve_solace_logo(subpath=None):
    return current_app.send_static_file("solace-logo-pnjee.png")


def serve_sean_page_scripts():
    return current_app.send_static_file("js/sean-pages.js")


# ==========================================
# 4. SHARED PROFILE & SETTINGS
# ==========================================

@account_required()
def profile_page():
    account = current_user()
    role = account.role
    profile = saved_profile(account)
    template = {"client": "user-profile.html", "therapist": "therapist-profile.html", "admin": "admin-profile.html"}
    return render_template(
        template[role], role=role, active_page="profile", active_tab="profile",
        profile=profile, user=account_display(account, profile["name"]),
    )


@account_required()
def settings_page():
    account = current_user()
    profile = saved_profile(account)
    return render_template(
        "index.html", role=account.role, active_tab="settings", active_page="settings",
        profile=profile, user=account_display(account, profile["name"]),
    )


@account_required()
@csrf_required
def update_profile(role):
    account = current_user()
    if role != account.role:
        return jsonify(error="You can only edit your own profile."), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected a profile object."), 400
    locked = {"email", "access_level", "security_status", "license"}
    editable = set(PROFILE_DEFAULTS[role]) - locked
    if payload.keys() - editable:
        return jsonify(error="One or more profile fields cannot be edited."), 400
    for key, value in payload.items():
        if isinstance(PROFILE_DEFAULTS[role][key], bool):
            if not isinstance(value, bool):
                return jsonify(error="Notification preferences must be true or false."), 400
        elif not isinstance(value, str) or len(value) > (2000 if key == "bio" else 120):
            return jsonify(error="A profile field exceeds its allowed length or format."), 400
    if "name" in payload and not payload["name"].strip():
        return jsonify(error="Display name is required."), 400
    # Serialize edits even when the account has no profile row yet.
    db.session.execute(select(User.id).where(User.id == account.id).with_for_update(key_share=True)).one()
    profile = saved_profile(account)
    profile.update(payload)
    stored = db.session.get(AccountProfile, account.id)
    if stored is None:
        stored = AccountProfile(user_id=account.id)
        db.session.add(stored)
    stored.data = json.dumps({key: profile[key] for key in editable})
    db.session.commit()
    return jsonify(profile)


def lock_therapist(therapist_id):
    return db.session.scalar(select(User).where(
        User.id == therapist_id, User.role == "therapist",
    ).with_for_update(key_share=True).execution_options(populate_existing=True))


@account_required("client")
@csrf_required
def create_appointment():
    account = current_user()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected an appointment request object."), 400
    try:
        therapist_id = payload["therapist_id"]
        if type(therapist_id) is not int or not 0 < therapist_id < 2**63:
            raise ValueError
        appointment_date = date.fromisoformat(payload["date"])
        time = payload["time"]
        if time not in TIME_SLOTS:
            raise ValueError
        starts_at = appointment_start(appointment_date, time)
        if starts_at <= appointment_times.booking_now():
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return jsonify(error="Choose an available therapist, future date, and time slot."), 400

    # Both booking writers lock the same therapist before inspecting a slot.
    therapist = lock_therapist(therapist_id)
    if therapist is None or therapist.status != "active":
        return jsonify(error="Therapist is unavailable."), 404
    appointment_day = appointment_date.isoformat()
    conflict = db.session.scalar(select(Appointment.id).where(
        Appointment.therapist_id == therapist_id, Appointment.date == appointment_day,
        Appointment.time == time,
        or_(Appointment.status == "Confirmed",
            and_(Appointment.client_id == account.id, Appointment.status == "Pending")),
    ).limit(1))
    conflict_message = "That appointment was already requested or the slot is booked."
    if conflict is not None:
        return jsonify(error=conflict_message), 409
    appointment = Appointment(
        client=saved_profile(account)["name"], client_email=account.email,
        therapist=therapist.name, date=appointment_day, time=time,
        client_id=account.id, therapist_id=therapist_id,
    )
    db.session.add(appointment)
    try:
        db.session.flush()
        result = appointment_summary(appointment)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        if unique_conflict(error, "uq_appointments_pending_request"):
            return jsonify(error=conflict_message), 409
        raise
    return jsonify(result), 201


@account_required("therapist")
@csrf_required
def update_appointment(appointment_id):
    payload = request.get_json(silent=True)
    status = payload.get("status") if isinstance(payload, dict) else None
    if status not in ("Confirmed", "Completed", "Cancelled"):
        return jsonify(error="Invalid appointment status."), 400
    expected_status = payload.get("expected_status")
    if expected_status not in ("Pending", "Confirmed"):
        return jsonify(error="Expected appointment status must be Pending or Confirmed."), 400
    if not 0 < appointment_id < 2**63:
        return jsonify(error="Appointment not found."), 404
    therapist_id = current_user().id
    therapist = lock_therapist(therapist_id)
    if therapist is None or therapist.status != "active":
        return jsonify(error="You do not have access to this action."), 403
    appointment = db.session.scalar(select(Appointment).where(
        Appointment.id == appointment_id, Appointment.therapist_id == therapist_id,
        Appointment.client_id.is_not(None),
    ).with_for_update())
    if appointment is None:
        return jsonify(error="Appointment not found."), 404
    if appointment.status != expected_status:
        return jsonify(error="This appointment has changed. Reload the list before acting again.",
                       code="stale_state"), 409
    allowed = {"Pending": ("Confirmed", "Cancelled"), "Confirmed": ("Completed", "Cancelled")}
    if status not in allowed.get(appointment.status, ()):
        return jsonify(error="Invalid appointment status transition."), 409
    appointment.status = status
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        if unique_conflict(error, "uq_appointments_confirmed_slot"):
            return jsonify(error="You already confirmed another appointment at that time.", code="slot_conflict"), 409
        raise
    return jsonify(id=appointment_id, status=status, evaluated_at=appointment_times.booking_now().timestamp())


# ==========================================
# 6. REGISTER MODULAR BLUEPRINTS
# ==========================================

from routes.client_routes import client_bp
from routes.admin_routes import admin_bp
from routes.therapist_routes import therapist_bp
from routes.auth_routes import auth_bp, provision_admin
from routes.chat_routes import chat_bp


def create_app(test_config=None):
    app = SolaceApp(
        __name__, template_folder=frontend_directory("templates"),
        static_folder=frontend_directory("static"), static_url_path="/static",
    )
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_REFRESH_EACH_REQUEST=False,
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    app.config.update(database_config() if test_config is None else test_config)
    db.init_app(app)
    migrate.init_app(app, db, directory=MIGRATIONS_DIR, render_as_batch=False)
    app.config["EXPECTED_MIGRATION_HEADS"] = frozenset(ScriptDirectory(MIGRATIONS_DIR).get_heads())
    app.jinja_env.globals.update(csrf_token=csrf_token, current_user=current_user, dashboard_url=dashboard_url)
    app.register_error_handler(DBAPIError, handle_database_error)
    app.after_request(prevent_account_response_caching)
    app.add_url_rule("/health/live", view_func=health_live)
    app.add_url_rule("/health/ready", view_func=health_ready)
    app.add_url_rule("/styles.css", view_func=serve_css)
    app.add_url_rule("/<path:subpath>/styles.css", view_func=serve_css)
    app.add_url_rule("/solace-logo-pnjee.png", view_func=serve_solace_logo)
    app.add_url_rule("/static/solace-logo-pnjee.png", view_func=serve_solace_logo)
    app.add_url_rule("/<path:subpath>/solace-logo-pnjee.png", view_func=serve_solace_logo)
    app.add_url_rule("/sean-pages.js", view_func=serve_sean_page_scripts)
    app.add_url_rule("/profile", view_func=profile_page)
    app.add_url_rule("/settings", view_func=settings_page)
    app.add_url_rule("/api/profile/<role>", view_func=update_profile, methods=["PUT"])
    app.add_url_rule("/api/appointments", view_func=create_appointment, methods=["POST"])
    app.add_url_rule("/api/appointments/<int:appointment_id>", view_func=update_appointment, methods=["PATCH"])
    app.register_blueprint(client_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(therapist_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(chat_bp)
    app.cli.add_command(provision_admin)
    return app
