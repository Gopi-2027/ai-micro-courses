import json
from hashlib import sha256
from types import SimpleNamespace

from flask_login import current_user
from sqlalchemy import null, or_
from sqlalchemy.orm import joinedload

from app.models import Course, CourseStatus, Role


def content(course):
    return {
        "title": course.title,
        "description": course.description,
        "level": course.level,
        "modules": [
            {
                "id": m.id,
                "title": m.title,
                "content": m.content,
                "quizId": m.quiz.id if m.quiz else None,
                "questions": len(m.quiz.questions) if m.quiz else 0,
            }
            for m in course.modules
        ],
        "materials": [m.id for m in course.materials if not m.removed],
        "uploads": [m.createdAt.isoformat() for m in course.materials if not m.removed],
    }


def fingerprint(shown):
    return sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()


def page(course, shown, status, label):
    return SimpleNamespace(
        **{**shown, "modules": [SimpleNamespace(**m) for m in shown["modules"]]},
        id=course.id,
        creator=course.creator,
        status=status,
        statusLabel=label,
    )


def liveCopy(course):
    if course.live:
        return page(course, course.live, CourseStatus.PUBLISHED, "Published")
    if course.status == CourseStatus.PUBLISHED:
        return page(course, content(course), CourseStatus.PUBLISHED, "Published")
    return None


def onlyLive():
    return (
        Course.query.filter(or_(Course.live.isnot(null()), Course.status == CourseStatus.PUBLISHED))
        .options(joinedload(Course.creator))
        .order_by(Course.id)
    )


def visible(course):
    if current_user.role == Role.LEARNER:
        return liveCopy(course)
    if current_user.role == Role.DESIGNER and course.createdById != current_user.id:
        return None
    return page(course, content(course), course.status, course.statusLabel)
