from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app.extensions import db
from app.models import LEVELS, LearnerProfile, Role, logAction
from app.routes.auth import rolesRequired

bp = Blueprint("profile", __name__, url_prefix="/profile")

PACES = ["Slow", "Steady", "Fast"]


@bp.route("/", methods=["GET", "POST"])
@rolesRequired(Role.LEARNER)
def edit():
    prof = current_user.profile

    if request.method == "POST":
        goals = request.form.get("goals", "").strip()[:1000]
        skillLevel = request.form.get("skillLevel")
        pace = request.form.get("pace")
        topicInterest = request.form.get("topicInterest", "").strip()[:200]

        if prof is None:
            prof = LearnerProfile(userId=current_user.id)
            db.session.add(prof)

        prof.goals = goals
        prof.skillLevel = skillLevel if skillLevel in LEVELS else LEVELS[0]
        prof.pace = pace if pace in PACES else "Steady"
        prof.topicInterest = topicInterest

        logAction(current_user, "updateLearnerProfile")
        db.session.commit()
        flash("Profile saved - your recommended pathway has been updated.", "success")
        return redirect(url_for("dashboard.home"))

    return render_template("auth/profile.html", profile=prof, paces=PACES)
