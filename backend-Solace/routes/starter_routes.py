from flask import Blueprint, render_template, redirect
from auth_helpers import current_user, dashboard_url_for

starter_bp = Blueprint("starter", __name__)


@starter_bp.route("/")
def starter():
    # Send active logged-in users straight to their role dashboard
    user = current_user()
    if user and user.status == "active":
        return redirect(dashboard_url_for(user.role))
    return render_template("starter.html")


@starter_bp.route("/about")
def about():
    return render_template("about.html")