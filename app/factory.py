import os
from secrets import token_hex
from flask import Flask, abort, render_template, request, session
from sqlalchemy import event
from app import demo
from app.extensions import db, loginManager, migrate
from app.models import LEVELS
from app.services.words import plural

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}

PROBLEMS = {
    400: "This page was open too long or the form was incomplete. Go back, reload the page and try again.",
    403: "You do not have permission to do that.",
    404: "That page does not exist, or you cannot open it.",
    405: "That page cannot be opened that way.",
    413: "That upload is too big. The limit is 5 MB.",
    500: "Something went wrong on our side. Try again in a moment.",
}


def createApp(demoMode=False):
    app = Flask(__name__)
    root = os.path.dirname(app.root_path)
    app.config.from_pyfile(os.path.join(root, "config.py"))
    app.config["DEMO"] = demoMode

    db.init_app(app)
    loginManager.init_app(app)
    migrate.init_app(app, db, directory=os.path.join(root, "migrations"), render_as_batch=True)

    with app.app_context():
        if db.engine.dialect.name == "sqlite":
            event.listen(
                db.engine,
                "connect",
                lambda connection, _: connection.execute("pragma foreign_keys=on"),
            )

    from app.routes import (
        admin,
        analytics,
        auth,
        chat,
        courses,
        dashboard,
        drafts,
        materials,
        profile,
    )

    app.register_blueprint(auth.bp)
    app.register_blueprint(dashboard.bp)
    app.register_blueprint(courses.bp)
    app.register_blueprint(drafts.bp)
    app.register_blueprint(materials.bp)
    app.register_blueprint(chat.bp)
    app.register_blueprint(profile.bp)
    app.register_blueprint(analytics.bp)
    app.register_blueprint(admin.bp)

    @app.before_request
    def guard():
        if app.config["DEMO"] and request.host.split(":")[0] not in demo.HOSTS:
            abort(403)
        if "csrf" not in session:
            session["csrf"] = token_hex(16)
        if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
            abort(400)

    @app.after_request
    def protect(response):
        response.headers.update(HEADERS)
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    def explain(error):
        db.session.rollback()
        return render_template("error.html", text=PROBLEMS[error.code]), error.code

    for code in PROBLEMS:
        app.register_error_handler(code, explain)

    app.jinja_env.globals["csrf"] = lambda: session["csrf"]
    app.jinja_env.globals["demo"] = demo
    app.jinja_env.globals["levels"] = LEVELS
    app.jinja_env.globals["plural"] = plural

    return app
