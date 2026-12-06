from flask import Blueprint, abort, flash, redirect, render_template, url_for

from auth_helpers import account_display, account_required, csrf_required, current_user
from sqlalchemy import func, select, update

from extensions import db
from models.user import User

admin_bp = Blueprint("admin", __name__)


@admin_bp.before_request
@account_required("admin")
def require_administrator():
    pass


@admin_bp.route("/admin/dashboard")
@admin_bp.route("/admin")
def admin_dashboard():
    user = account_display(current_user())
    admin_count = db.session.scalar(select(func.count()).select_from(User).where(
        User.role == "admin", User.status == "active",
    ))
    pending_users = db.session.scalars(select(User).where(
        User.role == "therapist", User.status == "pending",
    ).order_by(User.id.desc()).limit(5))
    pending_verifications = [{"name": user.name, "date": user.created_at.date().isoformat()} for user in pending_users]
    return render_template(
        "index.html",
        role="admin",
        active_tab="dashboard",
        active_page="dashboard",
        user=user,
        admin_count=admin_count,
        pending_verifications=pending_verifications,
    )

@admin_bp.route("/admin/user-management")
def admin_user_management():
    users = db.session.execute(select(User.name, User.email, User.role, User.status).order_by(User.name, User.id)).all()
    return render_template("admin-user-management.html", users=users, user=account_display(current_user()))


@admin_bp.route("/admin/reports")
def admin_reports():
    return render_template(
        "admin-reports.html", role="admin", user=account_display(current_user()), feature_title="Reports",
    )


@admin_bp.route("/admin/therapist-verification")
def admin_therapist_verification():
    return render_therapist_verification()


def render_therapist_verification(error=None):
    pending = db.session.execute(select(User.id, User.name, User.email).where(
        User.role == "therapist", User.status == "pending",
    ).order_by(User.id)).all()
    return render_template(
        "admin-therapist-verification.html", pending=pending, user=account_display(current_user()), error=error,
    )


@admin_bp.route("/admin/therapist/verify/<int:id>", methods=["POST"], defaults={"approve": True})
@admin_bp.route("/admin/therapist/reject/<int:id>", methods=["POST"], defaults={"approve": False})
@csrf_required
def admin_therapist_action(id, approve):
    if not 0 < id < 2**63:
        return render_therapist_verification("Account was not found."), 404

    # The pending predicate makes competing or repeated decisions mutually exclusive.
    decided_id = db.session.scalar(
        update(User)
        .where(User.id == id, User.role == "therapist", User.status == "pending")
        .values(status="active" if approve else "suspended")
        .returning(User.id)
    )
    if decided_id is None:
        if db.session.scalar(select(User.id).where(User.id == id)) is None:
            return render_therapist_verification("Account was not found."), 404
        return render_therapist_verification("Account is not a pending therapist."), 409

    db.session.commit()
    flash("Therapist approved." if approve else "Therapist rejected.")
    return redirect(url_for("admin.admin_therapist_verification"), code=303)


@admin_bp.route("/admin/reports/resolve/<string:id>", methods=["POST"])
@csrf_required
def admin_report_resolve(id):
    abort(501, description="Report resolution is not available yet.")


@admin_bp.get("/admin/appointments", endpoint="appointments", defaults={"title": "Appointments"})
@admin_bp.get("/admin/history", endpoint="history", defaults={"title": "History"})
@admin_bp.get("/admin/messages", endpoint="messages", defaults={"title": "Messages"})
@admin_bp.get("/admin/settings/privacy", endpoint="privacy", defaults={"title": "Privacy / Administration"})
def admin_placeholder(title):
    return render_template(
        "feature-placeholder.html", role="admin", user=account_display(current_user()), feature_title=title,
    )
