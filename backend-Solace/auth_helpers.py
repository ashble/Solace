from functools import wraps
from flask import jsonify, redirect, request, session
from models import User


def current_user():
    user_id = session.get("user_id")
    return db_get_user(user_id) if user_id else None


def db_get_user(user_id):
    from extensions import db
    return db.session.get(User, user_id)


def _wants_json():
    if request.path.startswith("/api/") or request.method != "GET" or request.is_json:
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return best == "application/json" and (
        request.accept_mimetypes["application/json"] > request.accept_mimetypes["text/html"]
    )


def dashboard_url_for(role):
    return {"client": "/client", "therapist": "/therapist", "admin": "/admin"}.get(role, "/login")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user or user.status != "active":
            session.clear()
            if _wants_json():
                return jsonify(error="Authentication required."), 401
            return redirect("/login")
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    """Require an active session user with one of the supplied roles."""
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = current_user()
            if not user or user.status != "active":
                session.clear()
                if _wants_json():
                    return jsonify(error="Authentication required."), 401
                return redirect("/login")
            if user.role not in roles:
                if _wants_json():
                    return jsonify(error="You do not have permission to perform this action."), 403
                return redirect(dashboard_url_for(user.role))
            return view(*args, **kwargs)
        return wrapped
    return decorate


def csrf_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        from flask import request
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            token = session.get("csrf_token")
            if not token or request.headers.get("X-CSRF-Token") != token:
                return jsonify(error="Invalid CSRF token."), 403
        return view(*args, **kwargs)
    return wrapped
