import os
from datetime import datetime
from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_from_directory
from extensions import db
from models import Report, TherapistVerification, User
from auth_helpers import csrf_required, current_user, role_required
from routes.auth_routes import perform_2fa_disable, perform_2fa_setup, perform_2fa_status, perform_2fa_verify

admin_bp = Blueprint("admin", __name__)


def _admin_page_user():
    record = current_user()
    name = record.name if record else "Solace Administrator"
    return {"name": name, "display_name": name, "role": "Administrator"}


@admin_bp.route("/admin")
@admin_bp.route("/admin/dashboard")
@role_required("admin")
def admin_dashboard():
    all_reports = Report.query.order_by(Report.created_at.desc()).all()
    active_admins = sum(1 for a in User.query.filter_by(role="admin", status="active").all() if a.is_online)
    stats = {
        "total_reports": len(all_reports),
        "urgent_reports": sum(1 for report in all_reports if (report.severity or "").lower() == "urgent"),
        "admins_online": active_admins,
    }
    pending_verifications = [
        {"name": item.user.name if item.user else "Unknown therapist",
         "date": item.submitted_at.strftime("%B %d, %Y") if item.submitted_at else ""}
        for item in TherapistVerification.query.filter(TherapistVerification.status.in_(["pending", "Pending"]))
        .order_by(TherapistVerification.submitted_at.desc()).all()
    ]
    recent_reports = [
        {"name": f"{report.concern_type} — {report.reported_user_label}",
         "date": report.created_at.strftime("%B %d, %Y") if report.created_at else ""}
        for report in all_reports[:3]
    ]
    return render_template("admin-dashboard.html", role="admin", active_tab="dashboard",
                           active_page="dashboard", user=_admin_page_user(), stats=stats,
                           pending_verifications=pending_verifications, recent_reports=recent_reports)


@admin_bp.route("/admin/users")
@admin_bp.route("/admin/user-management")
@role_required("admin")
def admin_user_management():
    role_names = {"client": "Client", "therapist": "Therapist", "admin": "Administrator"}
    users = []
    for item in User.query.order_by(User.created_at.desc()).all():
        verif_label = "Verified" if item.status == "active" else "—"
        if item.role == "therapist" and item.therapist_verifications:
            latest = sorted(item.therapist_verifications, key=lambda v: v.id, reverse=True)[0]
            verif_map = {"approved": "Verified", "pending": "Pending", "rejected": "Rejected"}
            verif_label = verif_map.get((latest.status or "").lower(), "Pending")
        status_label = "Suspended" if item.status == "pending" else item.status.title()
        users.append({
            "id": item.id,
            "name": item.name,
            "email": item.email,
            "role": role_names.get(item.role, item.role.title()),
            "status": status_label,
            "joined": item.created_at.strftime("%B %d, %Y") if item.created_at else "—",
            "verif": verif_label,
        })
    return render_template("admin-user-management.html", role="admin", active_tab="users",
                           users=users, user=_admin_page_user(), active_page="users")


@admin_bp.patch("/admin/users/<int:user_id>/status")
@role_required("admin")
@csrf_required
def admin_update_user_status(user_id):
    target = db.session.get(User, user_id)
    if target is None:
        return jsonify(error="User not found."), 404
    payload = request.get_json(silent=True) or {}
    status = str(payload.get("status", "")).strip().lower()
    if status not in {"active", "flagged", "suspended"}:
        return jsonify(error="Invalid status."), 400
    target.status = status
    if target.role == "therapist" and target.therapist_profile:
        target.therapist_profile.is_listed = status == "active"
    db.session.commit()
    return jsonify(id=target.id, status=target.status.title())


@admin_bp.route("/admin/reports")
@role_required("admin")
def admin_reports():
    reports = Report.query.order_by(Report.created_at.desc()).all()
    stats = {
        "total": len(reports),
        "urgent": sum(1 for report in reports if (report.severity or "").lower() == "urgent"),
        "pending": sum(1 for report in reports if (report.status or "").lower() == "pending"),
        "resolved": sum(1 for report in reports if (report.status or "").lower() == "resolved"),
    }
    return render_template("admin-reports.html", role="admin", active_tab="reports",
                           reports=reports, stats=stats, user=_admin_page_user(), active_page="reports")


@admin_bp.patch("/admin/reports/<int:report_id>/status")
@role_required("admin")
@csrf_required
def admin_report_update_status(report_id):
    report = db.session.get(Report, report_id)
    if report is None:
        abort(404)
    payload = request.get_json(silent=True) or {}
    status = str(payload.get("status", "")).strip().lower()
    if status not in {"pending", "resolved"}:
        return jsonify(error="Status must be pending or resolved."), 400
    report.status = status
    report.resolved_at = datetime.utcnow() if status == "resolved" else None
    db.session.commit()
    return jsonify(id=report.id, status=report.status,
                   resolved_at=report.resolved_at.isoformat() if report.resolved_at else None)


@admin_bp.route("/admin/verification")
@admin_bp.route("/admin/therapist-verification")
@role_required("admin")
def admin_therapist_verification():
    verifications = TherapistVerification.query.order_by(TherapistVerification.submitted_at.desc()).all()
    verifications_data = {}
    for item in verifications:
        status_title = (item.status or "pending").capitalize()
        name = item.user.name if item.user else f"Applicant #{item.id}"
        profile = item.user.therapist_profile if item.user else None
        verifications_data[item.id] = {
            "id": item.id,
            "name": name,
            "role": (profile.practice_name if profile and profile.practice_name else "Licensed Therapist"),
            "specialty": item.specialization or "",
            "license": item.license_number or "—",
            "experience": f"{item.experience_years or 1} Year" + ("" if (item.experience_years or 1) == 1 else "s"),
            "hours": "By appointment",
            "status": status_title,
            "rejectionReason": item.rejection_reason or "",
            "certSpecialty": item.specialization or "Mental Health Counseling",
            "licenseId": item.license_number or "—",
            "documentUrl": item.license_document_url or "",
            "submittedAt": item.submitted_at.strftime("%B %d, %Y") if item.submitted_at else "",
        }
    user = {"name": "Solace Administrator", "display_name": "Solace Administrator", "role": "Administrator"}
    return render_template(
        "admin-therapist-verification.html",
        role="admin",
        active_tab="verification",
        active_page="verification",
        verifications=verifications,
        verifications_data=verifications_data,
        user=user,
    )


@admin_bp.route("/admin/therapist/verify/<int:id>", methods=["POST"])
@admin_bp.route("/admin/therapist/reject/<int:id>", methods=["POST"])
@role_required("admin")
@csrf_required
def admin_therapist_action(id):
    verification = db.session.get(TherapistVerification, id)
    if verification is None:
        return jsonify(error="Verification not found."), 404
    if not verification.user:
        return jsonify(error="Verification has no associated user."), 409
    if verification.status.lower() != "pending":
        return jsonify(error="Only pending applications can be reviewed."), 409

    approve = request.path.endswith("/verify/" + str(id))
    payload = request.get_json(silent=True) or {}
    reason = str(payload.get("reason", "")).strip()
    if not approve and not reason:
        return jsonify(error="A rejection reason is required."), 400
    verification.reviewed_at = datetime.utcnow()
    if approve:
        verification.status = "approved"
        verification.rejection_reason = None
        verification.user.status = "active"
        if verification.user.therapist_profile:
            verification.user.therapist_profile.is_listed = True
    else:
        verification.status = "rejected"
        verification.rejection_reason = reason[:2000]
        verification.user.status = "suspended"
        if verification.user.therapist_profile:
            verification.user.therapist_profile.is_listed = False
    db.session.commit()
    return jsonify(id=verification.id, status=verification.status, user_status=verification.user.status)


@admin_bp.get("/admin/therapist/document/<int:verification_id>/<path:filename>")
@role_required("admin")
def admin_therapist_document(verification_id, filename):
    verification = db.session.get(TherapistVerification, verification_id)
    if not verification or not verification.license_document_url:
        abort(404)
    stored_name = os.path.basename(verification.license_document_url)
    if stored_name != filename:
        abort(404)
    return send_from_directory(current_app.config["CREDENTIAL_UPLOAD_FOLDER"], stored_name)


@admin_bp.get("/api/admin/2fa/status")
@role_required("admin")
def admin_2fa_status():
    return perform_2fa_status(current_user())


@admin_bp.post("/api/admin/2fa/setup")
@role_required("admin")
@csrf_required
def admin_2fa_setup():
    return perform_2fa_setup(current_user())


@admin_bp.post("/api/admin/2fa/verify")
@role_required("admin")
@csrf_required
def admin_2fa_verify():
    payload = request.get_json(silent=True) or {}
    return perform_2fa_verify(current_user(), str(payload.get("code") or "").strip())


@admin_bp.post("/api/admin/2fa/disable")
@role_required("admin")
@csrf_required
def admin_2fa_disable():
    payload = request.get_json(silent=True) or {}
    return perform_2fa_disable(current_user(), str(payload.get("code") or "").strip())
