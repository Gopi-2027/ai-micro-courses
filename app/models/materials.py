from collections import Counter
from datetime import datetime, timezone

from app.extensions import db
from app.services.words import terms


class Material(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    courseId = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    filename = db.Column(db.String(255), default="")
    rawText = db.deferred(db.Column(db.Text, default=""))
    removed = db.Column(db.Boolean, default=False)
    uploadedById = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    course = db.relationship(
        "Course", backref=db.backref("materials", cascade="all, delete-orphan")
    )
    uploadedBy = db.relationship("User")
    chunks = db.relationship(
        "MaterialChunk",
        backref="material",
        cascade="all, delete-orphan",
        order_by="MaterialChunk.chunkIndex",
    )


def countTerms(text):
    return dict(Counter(terms(text)))


class MaterialChunk(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    materialId = db.Column(db.Integer, db.ForeignKey("material.id"), nullable=False, index=True)
    courseId = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False, index=True)
    chunkIndex = db.Column(db.Integer, default=0)
    text = db.Column(db.Text, nullable=False)
    terms = db.Column(db.JSON, default=lambda row: countTerms(row.get_current_parameters()["text"]))
    vector = db.Column(db.LargeBinary)


class ChatLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    courseId = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False, index=True)
    userId = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    question = db.Column(db.Text, nullable=False)
    answer = db.Column(db.Text, nullable=False)
    usedFallback = db.Column(db.Boolean, default=False)
    topScore = db.Column(db.Float, default=0.0)
    matchedMaterialTitle = db.Column(db.String(200), default="")
    createdAt = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    user = db.relationship("User")
    course = db.relationship("Course")
