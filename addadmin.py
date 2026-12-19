from getpass import getpass

from flask_migrate import upgrade

from app.extensions import db
from app.factory import createApp
from app.models import Role, User, logAction
from app.routes.auth import SHORTEST


def main():
    with createApp().app_context():
        upgrade()
        name = input("Name: ").strip()
        email = input("Email: ").strip().lower()
        password = getpass("Password: ")
        if not name or "@" not in email or len(password) < SHORTEST:
            raise SystemExit(
                f"Enter a name, an email and a password of at least {SHORTEST} characters."
            )
        if User.query.filter_by(email=email).first():
            raise SystemExit("That email already has an account.")
        admin = User(name=name, email=email, role=Role.ADMIN)
        admin.setPassword(password)
        db.session.add(admin)
        logAction(None, "createAdmin", email)
        db.session.commit()
        print(f"Admin {email} created.")


main()
