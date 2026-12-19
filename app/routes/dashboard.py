from flask import Blueprint, render_template
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload, selectinload

from app.models import AuditLog, Course, CourseStatus, Role, User
from app.services import pathway
from app.services.live import liveCopy, onlyLive

bp = Blueprint("dashboard", __name__)

SHOWN = 50


@bp.route("/")
@login_required
def home():
    if current_user.role == Role.LEARNER:
        courses = [liveCopy(c) for c in onlyLive()]
        recommendation = pathway.recommend(current_user, courses)
        return render_template(
            "dashboard/learner.html", courses=courses[:SHOWN], recommendation=recommendation
        )

    recent = Course.query.options(
        joinedload(Course.creator), selectinload(Course.modules)
    ).order_by(Course.id.desc())

    if current_user.role == Role.DESIGNER:
        courses = recent.filter_by(createdById=current_user.id).limit(SHOWN).all()
        return render_template("dashboard/designer.html", courses=courses)

    if current_user.role == Role.SPONSOR:
        review = recent.filter_by(status=CourseStatus.REVIEW).all()
        published = onlyLive().limit(SHOWN).all()
        return render_template("dashboard/sponsor.html", review=review, published=published)

    users = User.query.order_by(User.name).limit(SHOWN).all()
    recentLogs = (
        AuditLog.query.options(joinedload(AuditLog.actor))
        .order_by(AuditLog.id.desc())
        .limit(15)
        .all()
    )
    return render_template(
        "dashboard/admin.html",
        courses=recent.limit(SHOWN).all(),
        users=users,
        recentLogs=recentLogs,
    )
