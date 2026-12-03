import os
import json
import re
import sqlite3
import secrets
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from werkzeug.utils import secure_filename
from extensions import db
from auth_helpers import _wants_json, csrf_required, current_user, dashboard_url_for

from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    send_from_directory,
    request,
    url_for,
)

# ==========================================
# 1. DIRECTORY SETUP & APP CONFIG
# ==========================================

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.abspath(
    os.path.join(CURRENT_DIR, "..", "frontend-Solace")
)

# Auto-detect templates directory
if os.path.isdir(os.path.join(FRONTEND_DIR, "templates")):
    TEMPLATES_DIR = os.path.join(FRONTEND_DIR, "templates")
else:
    TEMPLATES_DIR = os.path.join(CURRENT_DIR, "templates")

# Auto-detect static/CSS directory
if os.path.isdir(os.path.join(FRONTEND_DIR, "static")):
    STATIC_DIR = os.path.join(FRONTEND_DIR, "static")
elif os.path.isdir(os.path.join(CURRENT_DIR, "static")):
    STATIC_DIR = os.path.join(CURRENT_DIR, "static")
else:
    STATIC_DIR = CURRENT_DIR

app = Flask(
    __name__,
    template_folder=TEMPLATES_DIR,
    static_folder=STATIC_DIR,
    static_url_path="/static",
)

app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "false").lower() == "true"

DATABASE = os.path.join(CURRENT_DIR, "solace.db")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL") or ("sqlite:///" + DATABASE.replace("\\", "/"))
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["REPORT_UPLOAD_FOLDER"] = os.path.join(CURRENT_DIR, "uploads", "reports")
app.config["CREDENTIAL_UPLOAD_FOLDER"] = os.path.join(CURRENT_DIR, "uploads", "credentials")
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
db.init_app(app)


# ==========================================
# 2. DATABASE INITIALIZATION & HELPERS
# ==========================================

@contextmanager
def get_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db():
    with get_db() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client TEXT NOT NULL,
                therapist TEXT NOT NULL,
                client_email TEXT NOT NULL DEFAULT 'client@solace.com',
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                session_type TEXT NOT NULL DEFAULT 'Online consultation',
                status TEXT NOT NULL DEFAULT 'Pending',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS profiles (
                role TEXT PRIMARY KEY,
                data TEXT NOT NULL
            )
            """
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(appointments)")}
        if "client_email" not in columns:
            db.execute("ALTER TABLE appointments ADD COLUMN client_email TEXT NOT NULL DEFAULT 'client@solace.com'")
        for column, definition in {
            "client_id": "INTEGER REFERENCES users(id)",
            "therapist_id": "INTEGER REFERENCES users(id)",
            "scheduled_at": "TEXT",
            "duration_minutes": "INTEGER NOT NULL DEFAULT 50",
            "meeting_link": "TEXT",
            "legacy_booking_id": "INTEGER",
        }.items():
            if column not in columns:
                db.execute(f"ALTER TABLE appointments ADD COLUMN {column} {definition}")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_appointments_legacy_booking_id ON appointments(legacy_booking_id)")


init_db()


def render_first_template(template_list, **context):
    for t in template_list:
        if os.path.isfile(os.path.join(TEMPLATES_DIR, t)):
            return render_template(t, **context)
    return render_template(template_list[-1], **context)


def display_appointment_date(value):
    try:
        parsed = date.fromisoformat(value)
        return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
    except (TypeError, ValueError):
        return value


def appointment_sort_key(date_value, time_value):
    try:
        parsed = datetime.strptime(f"{date_value} {time_value}", "%Y-%m-%d %I:%M %p")
        return parsed.timestamp()
    except (TypeError, ValueError):
        return 0


# ==========================================
# 3. STATIC ASSET SERVERS
# ==========================================

@app.route("/styles.css")
@app.route("/<path:subpath>/styles.css")
def serve_css(subpath=None):
    return send_from_directory(os.path.join(FRONTEND_DIR, "static", "css"), "styles.css")

@app.route("/solace-logo-pnjee.png")
@app.route("/static/solace-logo-pnjee.png")
@app.route("/<path:subpath>/solace-logo-pnjee.png")
def serve_solace_logo(subpath=None):
    for folder in [
        STATIC_DIR,
        os.path.join(FRONTEND_DIR, "static"),
        os.path.join(STATIC_DIR, "css"),
        CURRENT_DIR,
    ]:
        if os.path.isfile(os.path.join(folder, "solace-logo-pnjee.png")):
            return send_from_directory(folder, "solace-logo-pnjee.png")
    return send_from_directory(STATIC_DIR, "solace-logo-pnjee.png")


@app.route("/sean-pages.js")
def serve_sean_page_scripts():
    js_directory = os.path.join(FRONTEND_DIR, "static", "js")
    if os.path.isdir(js_directory) and os.path.isfile(os.path.join(js_directory, "sean-pages.js")):
        return send_from_directory(js_directory, "sean-pages.js")
    return ("", 204)


# ==========================================
# 4. SHARED PROFILE & SETTINGS
# ==========================================

PROFILE_DEFAULTS = {
    "client": {
        "name": "CalmCloud27",
        "full_name": "CalmCloud27",
        "email": "Client@example.com",
        "phone": "",
        "profile_type": "Anonymous Profile",
        "bio": "I enjoy quiet moments, meaningful conversations, and finding small ways to grow each day.",
        "privacy": "Anonymous to other users",
        "timezone": "Asia/Manila",
        "contact_preference": "Email",
        "session_format": "Video",
        "preferred_time": "Evening",
        "message_alerts": True,
        "session_reminders": True,
        "public_profile": True,
        "therapist_profile": True,
        "two_factor": True,
        "contact_name": "",
        "contact_phone": "",
    },
    "therapist": {
        "name": "Dr. BBno$",
        "full_name": "Dr. BBno$",
        "email": "Therapist@example.com",
        "phone": "",
        "title": "Psychologist",
        "bio": "No introduction added yet.",
        "about": "No introduction added yet.",
        "education": "Doctorate in Clinical Psychology",
        "qualification": "Doctorate in Clinical Psychology",
        "specialty": "Psychological wellness",
        "specializations": "Psychological wellness",
        "certifications": "Licensed professional",
        "availability": "Online and in person",
        "availability_summary": "-",
        "license": "",
        "session_format": "Online and in person",
        "timezone": "",
        "working_days": "Mon,Tue,Wed,Thu,Fri",
        "working_hours": "09:00-17:00",
        "client_requests": True,
        "session_reminders": True,
        "client_messages": True,
        "two_factor": True,
    },
    "admin": {
        "name": "Solace Administrator",
        "full_name": "Solace Administrator",
        "email": "admin@solace.com",
        "title": "System Administrator",
        "bio": "Responsible for keeping the Solace community safe, supportive, and running smoothly.",
        "department": "Trust and Safety",
        "access_level": "Full platform administration",
        "security_status": "Two-step verification enabled",
        "two_factor": True,
        "notification_email": True,
        "notification_security": True,
        "notification_reports": True,
    },
}

_DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_ALLOWED_CRED_EXTS = {"png", "jpg", "jpeg", "webp", "pdf"}


def _format_days_range(days):
    indices = sorted({_DAY_NAMES.index(d) for d in days if d in _DAY_NAMES})
    parts = []
    i = 0
    while i < len(indices):
        j = i
        while j + 1 < len(indices) and indices[j + 1] == indices[j] + 1:
            j += 1
        if j - i >= 2:
            parts.append(f"{_DAY_NAMES[indices[i]]}–{_DAY_NAMES[indices[j]]}")
        else:
            for k in range(i, j + 1):
                parts.append(_DAY_NAMES[indices[k]])
        i = j + 1
    return ", ".join(parts)


def _format_hours_summary(days, start_time, end_time):
    if not days or not start_time or not end_time:
        return "No hours set"
    s = start_time[1:] if start_time.startswith("0") else start_time
    e = end_time[1:] if end_time.startswith("0") else end_time
    return f"{_format_days_range(days)} · {s}–{e}"


def _as_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "on"}
    if value is None:
        return default
    return bool(value)


def saved_profile(role, user_id=None):
    if user_id is not None:
        from models import TherapistAvailability, TherapistProfile, TherapistVerification, UserProfile
        account_profile = UserProfile.query.filter_by(user_id=user_id).first()
        data = json.loads(account_profile.data) if account_profile else {}
        user = db.session.get(User, user_id)
        merged = {
            **PROFILE_DEFAULTS[role],
            **data,
            "name": user.name if user else PROFILE_DEFAULTS[role]["name"],
            "full_name": user.name if user else PROFILE_DEFAULTS[role]["name"],
            "email": user.email if user else PROFILE_DEFAULTS[role]["email"],
        }
        if role == "therapist":
            tp = TherapistProfile.query.filter_by(user_id=user_id).first()
            if tp:
                if tp.bio and not data.get("about"):
                    merged["bio"] = tp.bio
                    merged["about"] = tp.bio
                if tp.specialties and not data.get("specializations"):
                    merged["specialty"] = tp.specialties
                    merged["specializations"] = tp.specialties
                if tp.contact_phone and not data.get("phone"):
                    merged["phone"] = tp.contact_phone
            latest_verif = (
                TherapistVerification.query
                .filter_by(user_id=user_id)
                .order_by(TherapistVerification.id.desc())
                .first()
            )
            if latest_verif:
                if latest_verif.license_number and not data.get("license"):
                    merged["license"] = latest_verif.license_number
                if latest_verif.license_document_url:
                    merged["credentials_label"] = os.path.basename(latest_verif.license_document_url)
            avail_rows = (
                TherapistAvailability.query
                .filter_by(therapist_id=user_id)
                .order_by(TherapistAvailability.weekday, TherapistAvailability.start_time)
                .all()
            )
            if avail_rows:
                days_list = [_DAY_NAMES[w] for w in sorted({r.weekday for r in avail_rows if 0 <= r.weekday < 7})]
                start_t = min(r.start_time for r in avail_rows)
                end_t = max(r.end_time for r in avail_rows)
                summary = _format_hours_summary(days_list, start_t, end_t)
                merged["working_days_list"] = days_list
                merged["working_days"] = ",".join(days_list)
                merged["hours_start"] = start_t
                merged["hours_end"] = end_t
                merged["working_hours"] = f"{start_t}-{end_t}"
                merged["hours_summary"] = summary
                if not data.get("availability_summary") or data.get("availability_summary") == "-":
                    merged["availability_summary"] = summary
            else:
                days_list = [d for d in str(merged.get("working_days", "")).split(",") if d in _DAY_NAMES]
                wh = str(merged.get("working_hours", "09:00-17:00")).split("-", 1)
                start_t = wh[0] if len(wh) == 2 and wh[0] else "09:00"
                end_t = wh[1] if len(wh) == 2 and wh[1] else "17:00"
                merged["working_days_list"] = days_list
                merged["hours_start"] = start_t
                merged["hours_end"] = end_t
                merged["hours_summary"] = _format_hours_summary(days_list, start_t, end_t)
        return merged
    with get_db() as conn:
        row = conn.execute("SELECT data FROM profiles WHERE role = ?", (role,)).fetchone()
    saved_data = json.loads(row["data"]) if row else {}
    return {**PROFILE_DEFAULTS[role], **saved_data}


def render_settings_page(expected_role=None):
    user_record = current_user()
    if not user_record or user_record.status != "active":
        if _wants_json():
            return jsonify(error="Authentication required."), 401
        return redirect("/login")
    role = user_record.role
    if role not in PROFILE_DEFAULTS:
        if _wants_json():
            return jsonify(error="Settings unavailable for this account."), 403
        return redirect("/")
    if expected_role and role != expected_role:
        if _wants_json():
            return jsonify(error="You do not have permission to view these settings."), 403
        return redirect(dashboard_url_for(role))
    profile = saved_profile(role, user_record.id)
    user = {
        "name": profile["name"],
        "display_name": profile["name"],
        "role": "Administrator" if role == "admin" else role.capitalize(),
    }
    templates = (
        ["therapist-settings.html", "settings.html", "index.html"]
        if role == "therapist"
        else ["settings.html", "index.html"]
    )
    return render_first_template(
        templates,
        role=role,
        active_tab="settings",
        active_page="settings",
        profile=profile,
        user=user,
    )


@app.route("/profile")
def profile_page():
    user_record = current_user()
    if not user_record or user_record.status != "active":
        return jsonify(error="Authentication required."), 401
    role = user_record.role
    if role not in PROFILE_DEFAULTS:
        return jsonify(error="Profile unavailable for this account."), 403
    profile = saved_profile(role, user_record.id)
    user = {
        "name": profile["name"],
        "display_name": profile["name"],
        "role": "Administrator" if role == "admin" else role.capitalize(),
    }
    templates = {
        "client": ["User-profile.html", "index.html"],
        "therapist": ["Therapist-profile.html", "index.html"],
        "admin": ["Admin-profile.html", "index.html"],
    }
    return render_first_template(
        templates.get(role, ["index.html"]),
        role=role,
        active_page="profile",
        active_tab="profile",
        profile=profile,
        user=user,
    )


@app.route("/settings")
def settings_page():
    return render_settings_page()


@app.route("/settings.html")
def settings_html_redirect():
    return redirect("/settings")


@app.route("/therapist-settings.html")
def therapist_settings_html_redirect():
    return redirect("/therapist/settings")


@app.route("/api/profile/<role>", methods=["PUT"])
@csrf_required
def update_profile(role):
    if role not in PROFILE_DEFAULTS:
        return jsonify(error="Unknown profile role."), 404
    user_record = current_user()
    if not user_record or user_record.status != "active":
        return jsonify(error="Authentication required."), 401
    if user_record.role != role:
        return jsonify(error="You can only update your own profile."), 403

    is_json = request.is_json
    payload = request.get_json(silent=True) if is_json else request.form.to_dict()
    payload = payload or {}

    profile = saved_profile(role, user_record.id)
    bool_keys = {
        "message_alerts", "session_reminders", "public_profile", "therapist_profile",
        "two_factor", "client_requests", "client_messages",
        "notification_email", "notification_security", "notification_reports",
    }

    for k, v in payload.items():
        if k in PROFILE_DEFAULTS[role] and k != "email":
            profile[k] = _as_bool(v, profile.get(k, False)) if k in bool_keys else v

    updated_name = str(payload.get("full_name") or payload.get("name") or "").strip()
    if updated_name:
        if len(updated_name) > 120:
            return jsonify(error="Full name must be 120 characters or fewer."), 400
        user_record.name = updated_name
        profile["name"] = updated_name
        profile["full_name"] = updated_name

    updated_email = str(payload.get("email") or "").strip().lower()
    if updated_email and updated_email != (user_record.email or "").lower():
        if not _EMAIL_RE.match(updated_email) or len(updated_email) > 120:
            return jsonify(error="Enter a valid email address."), 400
        existing = User.query.filter(db.func.lower(User.email) == updated_email, User.id != user_record.id).first()
        if existing:
            return jsonify(error="An account with this email already exists."), 409
        user_record.email = updated_email
        profile["email"] = updated_email

    # Keep legacy profile keys and new settings keys synchronized
    if "about" in payload:
        profile["bio"] = str(payload["about"])
    elif "bio" in payload:
        profile["about"] = str(payload["bio"])
    if "specializations" in payload:
        profile["specialty"] = str(payload["specializations"])
    elif "specialty" in payload:
        profile["specializations"] = str(payload["specialty"])
    if "qualification" in payload:
        profile["education"] = str(payload["qualification"])
        profile["certifications"] = str(payload["qualification"])
    elif "certifications" in payload:
        profile["qualification"] = str(payload["certifications"])
    if "availability_summary" in payload and str(payload["availability_summary"]).strip() not in {"", "-"}:
        profile["availability"] = str(payload["availability_summary"])

    from models import TherapistAvailability, TherapistProfile, TherapistVerification, UserProfile
    from routes.availability_routes import _find_future_conflicts, _parse_clock

    if role == "therapist":
        # Handle optional credential file upload from Therapist Settings
        uploaded = request.files.get("credentials") if request.files else None
        if uploaded and uploaded.filename:
            if "." not in uploaded.filename or uploaded.filename.rsplit(".", 1)[1].lower() not in _ALLOWED_CRED_EXTS:
                return jsonify(error="Credentials must be a PNG, JPG, WEBP, or PDF file."), 400
            uploaded.stream.seek(0, os.SEEK_END)
            size = uploaded.stream.tell()
            uploaded.stream.seek(0)
            if size > 10 * 1024 * 1024:
                return jsonify(error="Credential document must be 10 MB or smaller."), 400
            original = secure_filename(uploaded.filename) or "credential"
            ext = original.rsplit(".", 1)[1].lower()
            stored_name = f"{uuid.uuid4().hex}.{ext}"
            upload_dir = app.config.get("CREDENTIAL_UPLOAD_FOLDER")
            os.makedirs(upload_dir, exist_ok=True)
            uploaded.save(os.path.join(upload_dir, stored_name))
            verif = (
                TherapistVerification.query
                .filter_by(user_id=user_record.id)
                .order_by(TherapistVerification.id.desc())
                .first()
            )
            if verif:
                verif.license_document_url = f"/admin/therapist/document/{verif.id}/{stored_name}"
            else:
                verif = TherapistVerification(
                    user_id=user_record.id,
                    license_number=str(profile.get("license") or "").strip() or "Pending",
                    specialization=str(profile.get("specializations") or "Mental Health Counseling")[:120],
                    license_document_url=stored_name,
                    status="approved" if user_record.status == "active" else "pending",
                )
                db.session.add(verif)
                db.session.flush()
                verif.license_document_url = f"/admin/therapist/document/{verif.id}/{stored_name}"
            profile["credentials_label"] = original

        tp = TherapistProfile.query.filter_by(user_id=user_record.id).first()
        if tp:
            if "about" in payload or "bio" in payload:
                tp.bio = profile.get("bio") or None
            if "specializations" in payload or "specialty" in payload:
                tp.specialties = profile.get("specializations") or None
            if "phone" in payload:
                tp.contact_phone = str(payload.get("phone") or "").strip()[:40] or None

        if "license" in payload and str(payload["license"]).strip():
            verif = (
                TherapistVerification.query
                .filter_by(user_id=user_record.id)
                .order_by(TherapistVerification.id.desc())
                .first()
            )
            if verif:
                verif.license_number = str(payload["license"]).strip()[:80]

        if _as_bool(payload.get("sync_availability"), False):
            raw_days = [d.strip() for d in str(payload.get("working_days", "")).split(",") if d.strip() in _DAY_NAMES]
            wh_parts = str(payload.get("working_hours", "")).split("-", 1)
            if len(wh_parts) != 2:
                return jsonify(error="Working hours must be in HH:MM-HH:MM format."), 400
            try:
                start_clock = _parse_clock(wh_parts[0].strip())
                end_clock = _parse_clock(wh_parts[1].strip())
            except ValueError as exc:
                return jsonify(error=str(exc)), 400
            if raw_days and start_clock >= end_clock:
                return jsonify(error="End time must be after start time."), 400

            weekdays = sorted({_DAY_NAMES.index(d) for d in raw_days})
            conflicts = _find_future_conflicts(
                user_record.id,
                lambda start_local, end_local: any(
                    wd == start_local.weekday()
                    and start_clock <= start_local.time()
                    and end_local.date() == start_local.date()
                    and end_local.time() <= end_clock
                    for wd in weekdays
                ),
            )
            if conflicts:
                return jsonify(
                    error="Cannot update working hours because they conflict with existing appointments.",
                    conflicts=conflicts,
                ), 409

            TherapistAvailability.query.filter_by(therapist_id=user_record.id).delete(synchronize_session=False)
            db.session.add_all([
                TherapistAvailability(
                    therapist_id=user_record.id,
                    weekday=wd,
                    start_time=start_clock.strftime("%H:%M"),
                    end_time=end_clock.strftime("%H:%M"),
                )
                for wd in weekdays
            ])
            summary = _format_hours_summary([_DAY_NAMES[w] for w in weekdays], start_clock.strftime("%H:%M"), end_clock.strftime("%H:%M"))
            profile["working_days"] = ",".join([_DAY_NAMES[w] for w in weekdays])
            profile["working_hours"] = f"{start_clock.strftime('%H:%M')}-{end_clock.strftime('%H:%M')}"
            profile["hours_summary"] = summary
            profile["availability_summary"] = summary
            profile["availability"] = summary

    # Strip ephemeral display-only fields before persisting
    persist_data = {k: v for k, v in profile.items() if k not in {"working_days_list", "hours_start", "hours_end", "hours_summary", "credentials_label"}}
    account_profile = UserProfile.query.filter_by(user_id=user_record.id).first()
    if account_profile:
        account_profile.data = json.dumps(persist_data)
    else:
        account_profile = UserProfile(user_id=user_record.id, data=json.dumps(persist_data))
        db.session.add(account_profile)
    db.session.commit()
    return jsonify(profile)


# ==========================================
# 5. APPOINTMENT APIS
# ==========================================

# ==========================================
# 6. REGISTER MODULAR BLUEPRINTS
# ==========================================

from routes.starter_routes import starter_bp
from routes.client_routes import client_bp
from routes.admin_routes import admin_bp
from routes.therapist_routes import therapist_bp
from routes.report_routes import report_bp
from routes.auth_routes import auth_bp
from routes.booking_routes import booking_bp, legacy_booking_bp
from routes.chat_routes import chat_bp
from routes.availability_routes import availability_bp
from models import Appointment, Report, ReportAttachment, User, TherapistVerification

app.register_blueprint(starter_bp)
app.register_blueprint(client_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(therapist_bp)
app.register_blueprint(report_bp)
app.register_blueprint(auth_bp)
app.register_blueprint(booking_bp)
app.register_blueprint(legacy_booking_bp)
app.register_blueprint(chat_bp)
app.register_blueprint(availability_bp)


def migrate_booking_rows():
    """Copy rows from the former ORM table into appointments without deleting its archive."""
    from sqlalchemy import inspect, text

    changed = False
    for item in Appointment.query.filter(
        (Appointment.client_id.is_(None)) | (Appointment.therapist_id.is_(None)) | (Appointment.scheduled_at.is_(None))
    ).all():
        if item.client_id is None and item.client_email:
            matched_client = User.query.filter(db.func.lower(User.email) == item.client_email.lower()).first()
            if matched_client and matched_client.role == "client":
                item.client_id = matched_client.id
                changed = True
        if item.therapist_id is None and item.therapist_name:
            matched_therapist = User.query.filter(
                db.func.lower(User.name) == item.therapist_name.lower(), User.role == "therapist"
            ).first()
            if matched_therapist:
                item.therapist_id = matched_therapist.id
                changed = True
        if item.scheduled_at is None:
            try:
                item.scheduled_at = datetime.strptime(f"{item.date} {item.time}", "%Y-%m-%d %I:%M %p").isoformat()
                changed = True
            except (TypeError, ValueError):
                pass
    if changed:
        db.session.commit()

    if "booking_appointments" not in inspect(db.engine).get_table_names():
        return
    columns = {column["name"] for column in inspect(db.engine).get_columns("booking_appointments")}
    needed = {"id", "client_id", "therapist_id", "scheduled_at", "duration_minutes", "status", "session_type", "notes", "created_at"}
    if not needed.issubset(columns):
        return
    rows = db.session.execute(text("SELECT * FROM booking_appointments ORDER BY id")).mappings().all()
    for row in rows:
        if Appointment.query.filter_by(legacy_booking_id=row["id"]).first():
            continue
        scheduled = datetime.fromisoformat(str(row["scheduled_at"]).replace("Z", "+00:00"))
        client = db.session.get(User, row["client_id"])
        therapist = db.session.get(User, row["therapist_id"])
        item = Appointment(
            client_id=client.id if client else None,
            therapist_id=therapist.id if therapist else None,
            client_name=client.name if client else f"Client #{row['client_id']}",
            therapist_name=therapist.name if therapist else f"Therapist #{row['therapist_id']}",
            client_email=client.email if client else "client@solace.com",
            date=scheduled.date().isoformat(),
            time=scheduled.strftime("%I:%M %p").lstrip("0"),
            scheduled_at=scheduled.isoformat(),
            duration_minutes=row["duration_minutes"],
            status=str(row["status"]).capitalize(),
            session_type=row["session_type"] or "Online consultation",
            notes=row["notes"] or "",
            legacy_booking_id=row["id"],
        )
        db.session.add(item)
    db.session.commit()


def ensure_user_presence_column():
    from sqlalchemy import inspect, text
    inspector = inspect(db.engine)
    user_cols = {col["name"] for col in inspector.get_columns("users")}
    if "last_seen_at" not in user_cols:
        db.session.execute(text("ALTER TABLE users ADD COLUMN last_seen_at DATETIME"))
    conv_cols = {col["name"] for col in inspector.get_columns("conversations")}
    if "conversation_type" not in conv_cols:
        db.session.execute(text("ALTER TABLE conversations ADD COLUMN conversation_type VARCHAR(20) NOT NULL DEFAULT 'peer'"))
    if "appointment_id" not in conv_cols:
        db.session.execute(text("ALTER TABLE conversations ADD COLUMN appointment_id INTEGER REFERENCES appointments(id)"))
    db.session.commit()


@app.before_request
def track_user_presence():
    if request.path.startswith("/static/") or request.path in {"/styles.css", "/solace-logo-pnjee.png", "/sean-pages.js"}:
        return
    user = current_user()
    if user and user.status == "active":
        now = datetime.utcnow()
        if not user.last_seen_at or (now - user.last_seen_at).total_seconds() >= 30:
            user.last_seen_at = now
            db.session.commit()


with app.app_context():
    db.create_all()
    ensure_user_presence_column()
    migrate_booking_rows()

# ==========================================
# 7. RUN SERVER
# ==========================================

if __name__ == "__main__":
    app.run(debug=True, port=5000)
