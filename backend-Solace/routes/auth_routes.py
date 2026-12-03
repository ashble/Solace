from datetime import datetime
import json
import os
import re
import secrets
import uuid

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from auth_helpers import csrf_required, current_user, dashboard_url_for, login_required
from extensions import db
from models import AdminTwoFactor, TherapistProfile, TherapistVerification, User, UserProfile, UserTwoFactor
from totp_helpers import build_otpauth_uri, generate_totp_secret, verify_totp

auth_bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
ALLOWED_CREDENTIAL_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "pdf"}
MAX_CREDENTIAL_BYTES = 10 * 1024 * 1024


def _user_payload(user):
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role}


def _allowed_credential(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_CREDENTIAL_EXTENSIONS


def _next_anonymous_username():
    existing = User.query.filter(db.func.lower(User.name).like("anonymous#%")).with_entities(User.name).all()
    highest = 0
    for (username,) in existing:
        suffix = str(username).split("#", 1)[1] if "#" in str(username) else ""
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    candidate = max(highest, len(existing)) + 1
    while User.query.filter(db.func.lower(User.name) == f"anonymous#{candidate}").first():
        candidate += 1
    return f"anonymous#{candidate}"


@auth_bp.route("/login")
def login():
    return render_template("login.html")


@auth_bp.route("/register")
def register():
    return render_template("register.html")


@auth_bp.get("/logout")
def logout_page():
    user = current_user()
    if user:
        user.last_seen_at = None
        db.session.commit()
    session.clear()
    return redirect("/")


@auth_bp.get("/api/csrf")
def csrf_token():
    session.setdefault("csrf_token", secrets.token_urlsafe(32))
    return jsonify(csrf_token=session["csrf_token"])


@auth_bp.get("/api/auth/me")
def me():
    user = current_user()
    if not user or user.status != "active":
        session.clear()
        return jsonify(user=None), 401
    return jsonify(user=_user_payload(user))


@auth_bp.post("/api/auth/login")
@csrf_required
def api_login():
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))

    if not email or not password:
        return jsonify(error="Email and password are required."), 400

    user = User.query.filter(db.func.lower(User.email) == email).first()
    if not user or not check_password_hash(user.password_hash, password):
        return jsonify(error="Invalid email or password."), 401

    if user.status == "pending":
        return jsonify(error="Your therapist account is awaiting admin verification."), 403
    if user.status != "active":
        return jsonify(error="This account is currently inactive."), 403

    tfa = get_or_migrate_user_2fa(user.id)
    if tfa and tfa.enabled and tfa.secret:
        totp_code = str(payload.get("totp_code") or "").strip()
        if not totp_code:
            return jsonify(error="Enter your 6-digit 2FA authenticator code.", requires_2fa=True), 401
        if not verify_totp(tfa.secret, totp_code):
            return jsonify(error="Invalid 6-digit 2FA verification code.", requires_2fa=True), 401

    user.last_seen_at = datetime.utcnow()
    db.session.commit()

    token = session.get("csrf_token") or secrets.token_urlsafe(32)
    session.clear()
    session["csrf_token"] = token
    session["user_id"] = user.id
    return jsonify(user=_user_payload(user), redirect=dashboard_url_for(user.role))


@auth_bp.post("/api/auth/register")
@csrf_required
def api_register():
    data = request.get_json(silent=True) if request.is_json else request.form
    data = data or {}

    name = str(data.get("name") or data.get("fullname") or "").strip()
    email = str(data.get("email") or "").strip().lower()
    password = str(data.get("password") or "")
    role = str(data.get("role") or "client").strip().lower()
    is_anonymous = str(data.get("anonymous") or "").strip().lower() in {"true", "1", "yes", "on"}

    if role not in {"client", "therapist"}:
        return jsonify(error="Role must be client or therapist."), 400
    if is_anonymous and role != "client":
        return jsonify(error="Only client accounts can register anonymously."), 400
    if not is_anonymous and (not name or len(name) > 120):
        return jsonify(error="Full name is required (120 characters or fewer)."), 400
    if not EMAIL_RE.match(email) or len(email) > 120:
        return jsonify(error="Enter a valid email address."), 400
    if len(password) < 8:
        return jsonify(error="Password must be at least 8 characters."), 400

    if User.query.filter(db.func.lower(User.email) == email).first():
        return jsonify(error="An account with this email already exists."), 409

    if role == "client":
        assigned_name = _next_anonymous_username() if is_anonymous else name
        user = User(
            name=assigned_name,
            email=email,
            password_hash=generate_password_hash(password),
            role="client",
            status="active",
            last_seen_at=datetime.utcnow(),
        )
        db.session.add(user)
        db.session.flush()
        if is_anonymous:
            db.session.add(
                UserProfile(
                    user_id=user.id,
                    data=json.dumps({
                        "profile_type": "Anonymous Profile",
                        "privacy": "Anonymous to other users",
                    }),
                )
            )
        db.session.commit()

        token = session.get("csrf_token") or secrets.token_urlsafe(32)
        session.clear()
        session["csrf_token"] = token
        session["user_id"] = user.id
        return jsonify(user=_user_payload(user), redirect="/client"), 201

    license_number = str(data.get("license") or data.get("license_number") or "").strip()
    specialization = str(data.get("specialization") or "Mental Health Counseling").strip() or "Mental Health Counseling"
    practice_name = str(data.get("practice_name") or "Licensed Therapist").strip() or "Licensed Therapist"
    try:
        experience_years = max(0, int(data.get("experience_years", 1) or 1))
    except (TypeError, ValueError):
        return jsonify(error="Experience years must be a whole number."), 400

    if not license_number or len(license_number) > 80:
        return jsonify(error="A valid license number is required for therapists."), 400

    uploaded = request.files.get("credentials") if request.files else None
    saved_path = None
    stored_name = None
    if uploaded and uploaded.filename:
        if not _allowed_credential(uploaded.filename):
            return jsonify(error="Credentials must be a PNG, JPG, WEBP, or PDF file."), 400
        uploaded.stream.seek(0, os.SEEK_END)
        size = uploaded.stream.tell()
        uploaded.stream.seek(0)
        if size > MAX_CREDENTIAL_BYTES:
            return jsonify(error="Credential document must be 10 MB or smaller."), 400
        original = secure_filename(uploaded.filename) or "credential"
        ext = original.rsplit(".", 1)[1].lower()
        stored_name = f"{uuid.uuid4().hex}.{ext}"
        upload_dir = current_app.config.get("CREDENTIAL_UPLOAD_FOLDER")
        os.makedirs(upload_dir, exist_ok=True)
        saved_path = os.path.join(upload_dir, stored_name)
        uploaded.save(saved_path)

    user = User(
        name=name,
        email=email,
        password_hash=generate_password_hash(password),
        role="therapist",
        status="pending",
    )
    try:
        db.session.add(user)
        db.session.flush()
        profile = TherapistProfile(
            user_id=user.id,
            practice_name=practice_name[:160],
            specialties=specialization[:120],
            languages="English",
            location="Online",
            is_listed=False,
        )
        verification = TherapistVerification(
            user_id=user.id,
            license_number=license_number,
            specialization=specialization[:120],
            experience_years=experience_years,
            license_document_url=stored_name,
            status="pending",
        )
        db.session.add(profile)
        db.session.add(verification)
        db.session.flush()
        if stored_name:
            verification.license_document_url = f"/admin/therapist/document/{verification.id}/{stored_name}"
        db.session.commit()
    except Exception:
        db.session.rollback()
        if saved_path and os.path.exists(saved_path):
            os.remove(saved_path)
        raise

    return jsonify(
        user=_user_payload(user),
        pending_verification=True,
        message="Account created! Your therapist credentials are pending admin verification.",
        redirect="/login",
    ), 201


@auth_bp.post("/api/auth/logout")
@csrf_required
def api_logout():
    user = current_user()
    if user:
        user.last_seen_at = None
        db.session.commit()
    session.clear()
    return jsonify(ok=True, redirect="/")


def get_or_migrate_user_2fa(user_id):
    """Return UserTwoFactor for user_id, migrating any legacy AdminTwoFactor row non-destructively."""
    record = UserTwoFactor.query.filter_by(user_id=user_id).first()
    if record:
        return record
    legacy = AdminTwoFactor.query.filter_by(user_id=user_id).first()
    if legacy:
        record = UserTwoFactor(
            user_id=user_id,
            secret=legacy.secret,
            pending_secret=legacy.pending_secret,
            enabled=legacy.enabled,
            verified_at=legacy.verified_at,
        )
        db.session.add(record)
        db.session.commit()
    return record


def is_user_2fa_enabled(user_id):
    record = get_or_migrate_user_2fa(user_id)
    return bool(record and record.enabled and record.secret)


def perform_2fa_status(user):
    return jsonify(enabled=is_user_2fa_enabled(user.id))


def perform_2fa_setup(user):
    record = get_or_migrate_user_2fa(user.id)
    if record and record.enabled:
        return jsonify(error="Two-factor authentication is already enabled."), 409
    pending = generate_totp_secret()
    if record:
        record.pending_secret = pending
    else:
        record = UserTwoFactor(user_id=user.id, pending_secret=pending, enabled=False)
        db.session.add(record)
    db.session.commit()
    return jsonify(
        enabled=False,
        manual_key=pending,
        otpauth_uri=build_otpauth_uri(pending, user.email),
        issuer="Solace",
        account=user.email,
    )


def perform_2fa_verify(user, code):
    record = get_or_migrate_user_2fa(user.id)
    if not record or not record.pending_secret:
        return jsonify(error="Start 2FA setup before verifying a code."), 400
    if not verify_totp(record.pending_secret, code):
        return jsonify(error="Invalid 6-digit verification code. Please try again."), 400
    record.secret = record.pending_secret
    record.pending_secret = None
    record.enabled = True
    record.verified_at = datetime.utcnow()
    db.session.commit()
    return jsonify(enabled=True, message="Two-factor authentication is now enabled.")


def perform_2fa_disable(user, code):
    record = get_or_migrate_user_2fa(user.id)
    if not record or not record.enabled or not record.secret:
        return jsonify(error="Two-factor authentication is not enabled."), 400
    if not verify_totp(record.secret, code):
        return jsonify(error="Enter your current 6-digit authenticator code to disable 2FA."), 400
    record.secret = None
    record.pending_secret = None
    record.enabled = False
    record.verified_at = None
    db.session.commit()
    return jsonify(enabled=False, message="Two-factor authentication has been disabled.")


@auth_bp.get("/api/auth/2fa/status")
@login_required
def auth_2fa_status():
    return perform_2fa_status(current_user())


@auth_bp.post("/api/auth/2fa/setup")
@login_required
@csrf_required
def auth_2fa_setup():
    return perform_2fa_setup(current_user())


@auth_bp.post("/api/auth/2fa/verify")
@login_required
@csrf_required
def auth_2fa_verify():
    payload = request.get_json(silent=True) or {}
    return perform_2fa_verify(current_user(), str(payload.get("code") or "").strip())


@auth_bp.post("/api/auth/2fa/disable")
@login_required
@csrf_required
def auth_2fa_disable():
    payload = request.get_json(silent=True) or {}
    return perform_2fa_disable(current_user(), str(payload.get("code") or "").strip())
