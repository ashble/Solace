import re
import secrets

import click
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask.cli import with_appcontext
from werkzeug.security import check_password_hash, generate_password_hash

from auth_helpers import DASHBOARDS, csrf_required
from auth_limits import retry_after
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError, TimeoutError

from database import database_status, unique_conflict
from extensions import db
from models.user import User

auth_bp = Blueprint("auth", __name__)
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(32))


def validate_account(name, email, password):
    if not name or len(name) > 120:
        return "Enter a display name of up to 120 characters."
    if len(email) > 120 or not EMAIL.fullmatch(email):
        return "Enter a valid email address."
    local, domain = email.split("@", 1)
    if (len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local
            or any(label.startswith("-") or label.endswith("-") or len(label) > 63
                   for label in domain.split("."))):
        return "Enter a valid email address."
    if not 12 <= len(password) <= 128:
        return "Use a password between 12 and 128 characters."
    return None


def create_account(name, email, password, role, status):
    db.session.add(User(name=name, email=email, password_hash=generate_password_hash(password),
                        role=role, status=status))
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        if unique_conflict(error, "uq_users_email_lower"):
            return False
        raise
    return True


def rate_limit_response(action):
    try:
        delay = retry_after(action)
    except (DBAPIError, TimeoutError) as error:
        # Pool exhaustion is not a DBAPI error. Psycopg normally exposes
        # statement cancellation and lock timeout as OperationalError.
        transient = isinstance(error, (OperationalError, TimeoutError))
        if isinstance(error, DBAPIError):
            state = getattr(error.orig, "sqlstate", "")
            transient = (transient or error.connection_invalidated
                         or state in {"57014", "55P03"} or (state or "").startswith("08"))
        if not transient:
            current_app.logger.error("Authentication limiter database operation failed unexpectedly.")
            raise
        current_app.logger.warning("Authentication limiter database temporarily unavailable.")
        return render_template(
            "account-unavailable.html",
            error="Sign-in and registration are temporarily unavailable. Please try again in a moment.",
        ), 503
    if delay is not None:
        return render_template(
            f"{action}.html", error="Too many attempts. Please wait a few minutes and try again.",
        ), 429, {"Retry-After": str(delay)}
    return None


@auth_bp.route("/login", methods=["GET", "POST"])
@csrf_required
def login():
    if request.method == "GET":
        return render_template("login.html")
    limited = rate_limit_response("login")
    if limited is not None:
        return limited
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    account = db.session.scalar(select(User).where(func.lower(User.email) == email))
    password_hash = account.password_hash if account else DUMMY_HASH
    if not 1 <= len(password) <= 128 or not check_password_hash(password_hash, password) or account is None:
        return render_template("login.html", error="Email or password is incorrect.", email=email), 401
    if account.status != "active":
        message = "Your account is awaiting verification." if account.status == "pending" else "This account cannot sign in."
        return render_template("login.html", error=message, email=email), 403
    session.clear()
    session["user_id"] = account.id
    session.permanent = True
    return redirect(url_for(DASHBOARDS[account.role]), code=303)


@auth_bp.route("/register", methods=["GET", "POST"])
@csrf_required
def register():
    if request.method == "GET":
        return render_template("register.html")
    limited = rate_limit_response("register")
    if limited is not None:
        return limited
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    role = request.form.get("role", "")
    password = request.form.get("password", "")
    values = {"name": name, "email": email, "role": role}
    error = validate_account(name, email, password)
    if role not in {"client", "therapist"}:
        error = "Choose Client or Therapist."
    elif not error and password != request.form.get("confirm"):
        error = "Passwords do not match."
    if error:
        return render_template("register.html", error=error, **values), 400

    status = "pending" if role == "therapist" else "active"
    if not create_account(name, email, password, role, status):
        return render_template("register.html", error="An account with that email already exists.", **values), 409
    flash("Account created. Therapist access is pending verification." if status == "pending"
          else "Account created. You can now sign in.")
    return redirect(url_for("auth.login"), code=303)


@auth_bp.post("/logout")
@csrf_required
def logout():
    session.clear()
    return redirect(url_for("client.landing_page"), code=303)


@click.command("create-admin")
@click.option("--name", prompt="Display name")
@click.option("--email", prompt=True)
@click.password_option()
@with_appcontext
def provision_admin(name, email, password):
    """Provision an administrator from the local Flask CLI."""
    name, email = name.strip(), email.strip().lower()
    error = validate_account(name, email, password)
    if error:
        raise click.ClickException(error)
    try:
        created = create_account(name, email, password, "admin", "active")
    except DBAPIError as error:
        message, _ = database_status(error)
        db.session.rollback()
        raise click.ClickException(message) from None
    if not created:
        raise click.ClickException("An account with that email already exists.")
    click.echo("Administrator created.")
