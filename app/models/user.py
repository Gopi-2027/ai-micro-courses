from datetime import datetime, timezone
from secrets import token_hex

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db


class Role:
    LEARNER = "learner"
    DESIGNER = "designer"
    SPONSOR = "sponsor"
    ADMIN = "admin"
    ALL = [LEARNER, DESIGNER, SPONSOR, ADMIN]
    LABELS = {
        LEARNER: "Learner",
        DESIGNER: "Course Designer",
        SPONSOR: "Sponsor / Reviewer",
        ADMIN: "Admin / Manager",
    }


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    passwordHash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(30), nullable=False, default=Role.LEARNER)
    disabled = db.Column(db.Boolean, default=False)
    sessionKey = db.Column(db.String(32), default=lambda: token_hex(16))
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    def setPassword(self, password):
        self.passwordHash = generate_password_hash(password)
        self.sessionKey = token_hex(16)

    def checkPassword(self, password):
        return check_password_hash(self.passwordHash, password)

    @property
    def roleLabel(self):
        return Role.LABELS.get(self.role, self.role)


class LearnerProfile(db.Model):
    userId = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    goals = db.Column(db.Text, default="")
    skillLevel = db.Column(db.String(50), default="Beginner")
    pace = db.Column(db.String(50), default="Steady")
    topicInterest = db.Column(db.Text, default="")
    updatedAt = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    user = db.relationship(
        "User", backref=db.backref("profile", uselist=False, cascade="all, delete-orphan")
    )


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actorId = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    action = db.Column(db.String(200), nullable=False)
    details = db.Column(db.Text, default="")
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), index=True)

    actor = db.relationship("User")


class LoginAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), nullable=False, index=True)
    address = db.Column(db.String(60), nullable=False, index=True)
    createdAt = db.Column(db.DateTime, nullable=False, index=True)


def logAction(actor, action, details=""):
    details = " ".join(details.splitlines())[:500]
    entry = AuditLog(actorId=actor.id if actor else None, action=action, details=details)
    db.session.add(entry)
