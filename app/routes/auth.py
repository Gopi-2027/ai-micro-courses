from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import generate_password_hash

from app import demo
from app.extensions import db, loginManager
from app.models import LoginAttempt, User, logAction

bp = Blueprint("auth", __name__)

WINDOW = timedelta(minutes=15)
PAIRLIMIT = 5
ADDRESSLIMIT = 30
EMAILLIMIT = 50
SHORTEST = 10

NOBODY = User(passwordHash=generate_password_hash("nobody"))


@loginManager.user_loader
def loadUser(userId):
    user = db.session.get(User, int(userId))
    if user is None or user.disabled or user.sessionKey != session.get("key"):
        return None
    return user


def tooMany(email, address):
    now = datetime.now(timezone.utc)
    LoginAttempt.query.filter(LoginAttempt.createdAt < now - WINDOW).delete()
    attempt = LoginAttempt(email=email, address=address, createdAt=now)
    db.session.add(attempt)
    db.session.commit()
    attempts = LoginAttempt.query
    blocked = (
        attempts.filter_by(email=email, address=address).count() > PAIRLIMIT
        or attempts.filter_by(address=address).count() > ADDRESSLIMIT
        or attempts.filter_by(email=email).count() > EMAILLIMIT
    )
    if blocked:
        db.session.delete(attempt)
        db.session.commit()
    return blocked


def verified(email, password):
    user = User.query.filter_by(email=email).first()
    right = (user or NOBODY).checkPassword(password)
    if password == demo.PASSWORD and not current_app.config["DEMO"]:
        return None
    return user if right and user and not user.disabled else None


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.home"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:120]
        address = request.remote_addr or ""

        if tooMany(email, address):
            flash("Too many attempts. Wait 15 minutes, then try again.", "error")
            return render_template("auth/login.html"), 429

        user = verified(email, request.form.get("password", ""))
        if user:
            LoginAttempt.query.filter_by(email=email, address=address).delete()
            login_user(user)
            session["key"] = user.sessionKey
            session.permanent = True
            logAction(user, "login")
            db.session.commit()
            return redirect(url_for("dashboard.home"))

        logAction(None, "failedLogin", email)
        db.session.commit()
        flash("Invalid email or password.", "error")

    return render_template("auth/login.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logAction(current_user, "logout")
    db.session.commit()
    logout_user()
    return redirect(url_for("auth.login"))


@bp.route("/password", methods=["GET", "POST"])
@login_required
def changePassword():
    if request.method == "POST":
        password = request.form.get("password", "")
        if not current_user.checkPassword(request.form.get("current", "")):
            flash("Your current password is not right.", "error")
        elif len(password) < SHORTEST:
            flash(f"Use at least {SHORTEST} characters.", "error")
        elif password != request.form.get("repeat"):
            flash("The two new passwords do not match.", "error")
        else:
            current_user.setPassword(password)
            logAction(current_user, "changePassword")
            db.session.commit()
            session["key"] = current_user.sessionKey
            flash("Password changed. Other devices have been signed out.", "success")
            return redirect(url_for("dashboard.home"))
    return render_template("auth/password.html", shortest=SHORTEST)


def rolesRequired(*roles):

    def decorator(viewFunc):
        @wraps(viewFunc)
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                flash("You do not have permission to view that page.", "error")
                return redirect(url_for("dashboard.home"))
            return viewFunc(*args, **kwargs)

        return login_required(wrapped)

    return decorator
