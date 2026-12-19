import re
from secrets import token_hex

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app.extensions import db
from app.models import AuditLog, Role, User, logAction
from app.routes.auth import SHORTEST, rolesRequired

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.route("/users", methods=["GET", "POST"])
@rolesRequired(Role.ADMIN)
def users():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", Role.LEARNER)

        if not name or len(name) > 120 or role not in Role.ALL:
            flash("A name of up to 120 characters and a valid role are required.", "error")
        elif len(email) > 120 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a full email address, such as name@example.com.", "error")
        elif len(password) < SHORTEST:
            flash(f"Use a password of at least {SHORTEST} characters.", "error")
        elif User.query.filter_by(email=email).first():
            flash("A user with that email already exists.", "error")
        else:
            user = User(name=name, email=email, role=role)
            user.setPassword(password)
            db.session.add(user)
            logAction(current_user, "createUser", f"{name} ({role})")
            db.session.commit()
            flash(f"User {name} created.", "success")

    people = User.query.order_by(User.name, User.id).paginate(per_page=50)
    return render_template(
        "admin/users.html", people=people, roles=Role.ALL, labels=Role.LABELS, shortest=SHORTEST
    )


def getUserOr404(userId):
    user = db.session.get(User, userId)
    if user is None:
        abort(404)
    return user


@bp.route("/users/<int:userId>/access", methods=["POST"])
@rolesRequired(Role.ADMIN)
def switchAccess(userId):
    user = getUserOr404(userId)
    if user.id == current_user.id:
        flash("You cannot disable your own account.", "error")
        return redirect(url_for("admin.users"))
    user.disabled = not user.disabled
    user.sessionKey = token_hex(16)
    logAction(current_user, "disableUser" if user.disabled else "enableUser", user.email)
    db.session.commit()
    flash(f"{user.name} can {'no longer' if user.disabled else 'now'} sign in.", "success")
    return redirect(url_for("admin.users"))


@bp.route("/users/<int:userId>/password", methods=["POST"])
@rolesRequired(Role.ADMIN)
def resetPassword(userId):
    user = getUserOr404(userId)
    password = request.form.get("password", "")
    if len(password) < SHORTEST:
        flash(f"Use a password of at least {SHORTEST} characters.", "error")
        return redirect(url_for("admin.users"))
    user.setPassword(password)
    logAction(current_user, "resetPassword", user.email)
    db.session.commit()
    flash(f"Password reset for {user.name}. They have been signed out everywhere.", "success")
    return redirect(url_for("admin.users"))


@bp.route("/audit-log")
@rolesRequired(Role.ADMIN)
def auditLog():
    logs = (
        AuditLog.query.options(db.joinedload(AuditLog.actor))
        .order_by(AuditLog.id.desc())
        .paginate(per_page=100)
    )
    return render_template("admin/audit-log.html", logs=logs)
