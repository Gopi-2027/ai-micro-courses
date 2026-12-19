import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from io import BytesIO

from flask import Blueprint, render_template, send_file
from flask_login import current_user
from sqlalchemy import func
from sqlalchemy.orm import defer, joinedload, selectinload

from app.extensions import db
from app.models import (
    AuditLog,
    ChatLog,
    Course,
    CourseStatus,
    Material,
    MaterialChunk,
    Module,
    ModuleCompletion,
    OutlineDraft,
    Quiz,
    QuizAttempt,
    QuizDraft,
    ReviewComment,
    Role,
    User,
)
from app.routes.auth import rolesRequired
from app.services.words import plural

bp = Blueprint("analytics", __name__, url_prefix="/analytics")

ENOUGH = 5


def countBy(column, names):
    rows = db.session.query(column, func.count()).group_by(column).all()
    return {**dict.fromkeys(names, 0), **dict(rows)}


def weakQuestions(quiz, attempts):
    weak = []
    for i, question in enumerate(quiz.questions):
        right = sum(a.answersJson[i : i + 1] == [question.correctIndex] for a in attempts)
        if attempts and right / len(attempts) < 0.5:
            weak.append(
                {
                    "question": question.questionText,
                    "correctRate": round(100 * right / len(attempts)),
                    "attempts": len(attempts),
                    "early": len(attempts) < ENOUGH,
                }
            )
    return weak


def quizOutcomes():
    attempts = defaultdict(list)
    for attempt in QuizAttempt.query:
        attempts[attempt.quizId].append(attempt)
    outcomes = []
    quizzes = Quiz.query.options(joinedload(Quiz.module), selectinload(Quiz.questions))
    for quiz in quizzes.order_by(Quiz.moduleId, Quiz.version):
        taken = attempts[quiz.id]
        scores = [100 * a.correctCount / a.totalCount for a in taken if a.totalCount]
        outcomes.append(
            {
                "module": quiz.module,
                "version": quiz.version,
                "attempts": len(taken),
                "avgScore": round(sum(scores) / len(scores)) if scores else None,
                "weakQuestions": weakQuestions(quiz, taken),
            }
        )
    return outcomes


def chatStats():
    rows = (
        db.session.query(
            Course.title,
            func.count(ChatLog.id),
            func.sum(db.case((ChatLog.usedFallback, 1), else_=0)),
        )
        .join(Course, Course.id == ChatLog.courseId)
        .group_by(Course.id)
        .order_by(Course.id)
        .all()
    )
    total = sum(queries for _, queries, _ in rows)
    fallback = sum(fallbacks for _, _, fallbacks in rows)
    return {
        "total": total,
        "fallback": fallback,
        "fallbackRate": round(100 * fallback / total) if total else 0,
        "byCourse": [{"course": c, "queries": q, "fallbacks": f} for c, q, f in rows],
    }


def progress():
    done = defaultdict(set)
    pairs = db.session.query(
        Module.courseId, ModuleCompletion.userId, ModuleCompletion.moduleId
    ).join(Module, Module.id == ModuleCompletion.moduleId)
    for courseId, userId, moduleId in pairs:
        done[courseId].add((userId, moduleId))

    rows = []
    for course in Course.query.options(selectinload(Course.modules)).order_by(Course.id):
        if course.live:
            ids = {m["id"] for m in course.live["modules"]}
        else:
            ids = {m.id for m in course.modules}
        counted = [pair for pair in done[course.id] if pair[1] in ids]
        if not counted and not course.live and course.status != CourseStatus.PUBLISHED:
            continue
        perLearner = Counter(userId for userId, _ in counted)
        rows.append(
            {
                "course": course.title,
                "modules": len(ids),
                "learners": len(perLearner),
                "completions": len(counted),
                "possible": len(ids) * len(perLearner),
                "finished": sum(count == len(ids) for count in perLearner.values()),
            }
        )
    return rows


def buildReport():
    rows = progress()
    return {
        "generatedAt": datetime.now(timezone.utc),
        "courseCounts": countBy(
            Course.status, [CourseStatus.DRAFT, CourseStatus.REVIEW, CourseStatus.PUBLISHED]
        ),
        "userCounts": countBy(User.role, Role.ALL),
        "quizOutcomes": quizOutcomes(),
        "chatStats": chatStats(),
        "materialCount": Material.query.filter(Material.removed.isnot(True)).count(),
        "chunkCount": MaterialChunk.query.join(Material)
        .filter(Material.removed.isnot(True))
        .count(),
        "completionCount": sum(row["completions"] for row in rows),
        "moduleCount": Module.query.filter(Module.removed.isnot(True)).count(),
        "progress": rows,
        "usage": sorted(
            (re.sub("([A-Z])", r" \1", action).capitalize(), count)
            for action, count in countBy(AuditLog.action, []).items()
        ),
        "auditLogCount": AuditLog.query.count(),
        "reviewCommentCount": ReviewComment.query.count(),
    }


@bp.route("/")
@rolesRequired(Role.ADMIN, Role.SPONSOR)
def dashboard():
    return render_template("admin/analytics.html", report=buildReport(), labels=Role.LABELS)


def countLines(report):
    courses = report["courseCounts"]
    chat = report["chatStats"]
    return [
        "# Evidence Export - AI-Powered Micro-Courses Prototype",
        f"Generated {report['generatedAt'].strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "## Courses",
        f"- Draft: {courses['draft']}",
        f"- In review: {courses['review']}",
        f"- Published: {courses['published']}",
        f"- Total modules: {report['moduleCount']}",
        "",
        "## Users",
        *(f"- {Role.LABELS[role]}: {report['userCounts'][role]}" for role in Role.ALL),
        "",
        "## Material and RAG chatbot",
        f"- Materials uploaded: {report['materialCount']}",
        f"- Chunks indexed: {report['chunkCount']}",
        f"- Chatbot queries: {chat['total']}",
        f"- Fallback rate: {chat['fallbackRate']}%",
        *(
            f"  - {row['course']}: {plural(row['queries'], 'query', 'queries')}, {plural(row['fallbacks'], 'fallback')}"
            for row in chat["byCourse"]
        ),
    ]


def quizLines(report):
    lines = ["", "## Quiz outcomes"]
    for outcome in report["quizOutcomes"]:
        title = f"- {outcome['module'].title} v{outcome['version']}"
        if outcome["avgScore"] is None:
            lines.append(f"{title}: no attempts yet")
        else:
            lines.append(
                f"{title}: {plural(outcome['attempts'], 'attempt')}, avg score {outcome['avgScore']}%"
            )
        for weak in outcome["weakQuestions"]:
            early = " (too few attempts to be sure)" if weak["early"] else ""
            lines.append(
                f'  - weak topic: "{weak["question"]}" - {weak["correctRate"]}% correct '
                f"across {plural(weak['attempts'], 'attempt')}{early}"
            )
    return lines


def progressLines(report):
    return [
        "",
        "## Progress",
        f"- Module completions recorded: {report['completionCount']}",
        *(
            f"  - {row['course']} ({plural(row['modules'], 'module')}): {plural(row['learners'], 'learner')}, "
            f"{row['completions']} of {row['possible']} possible module completions, "
            f"{row['finished']} finished every module"
            for row in report["progress"]
        ),
        "",
        "## Usage by action",
        *(f"- {action}: {count}" for action, count in report["usage"]),
    ]


def draftLines():
    outlines = OutlineDraft.query.options(
        joinedload(OutlineDraft.course), defer(OutlineDraft.modulesJson)
    )
    quizzes = QuizDraft.query.options(joinedload(QuizDraft.module), defer(QuizDraft.questionsJson))
    return [
        "",
        "## Generated drafts",
        *(
            f"- Outline v{d.version} for {d.course.title}: {d.status}, source {d.source}"
            for d in outlines.order_by(OutlineDraft.id)
        ),
        *(
            f"- Quiz v{d.version} for {d.module.title}: {d.status}, source {d.source}"
            for d in quizzes.order_by(QuizDraft.id)
        ),
    ]


def reviewLines(report):
    return [
        "",
        "## Governance trail",
        f"- Review comments logged: {report['reviewCommentCount']}",
        f"- Audit log entries: {report['auditLogCount']}",
        "",
        "## Review comment history",
        *(
            f"- [{c.createdAt.strftime('%Y-%m-%d %H:%M')}] {c.author.name} ({c.decision or 'note'}): {c.comment}"
            for c in ReviewComment.query.options(joinedload(ReviewComment.author)).order_by(
                ReviewComment.id
            )
        ),
    ]


def adminLines():
    chats = ChatLog.query.options(joinedload(ChatLog.course), defer(ChatLog.answer)).order_by(
        ChatLog.id
    )
    entries = AuditLog.query.options(joinedload(AuditLog.actor)).order_by(AuditLog.id)
    return [
        "",
        "## Chatbot log",
        *(
            f'- [{c.createdAt.strftime("%Y-%m-%d %H:%M")}] {c.course.title}: "{c.question}" '
            f"score {c.topScore:.2f}, fallback {c.usedFallback}"
            for c in chats
        ),
        "",
        "## Audit log",
        *(
            f"- [{a.createdAt.strftime('%Y-%m-%d %H:%M')}] {a.actor.name if a.actor else '-'}: {a.action} {a.details}"
            for a in entries
        ),
    ]


@bp.route("/export")
@rolesRequired(Role.ADMIN, Role.SPONSOR)
def export():
    report = buildReport()
    lines = (
        countLines(report)
        + quizLines(report)
        + progressLines(report)
        + draftLines()
        + reviewLines(report)
    )
    if current_user.role == Role.ADMIN:
        lines += adminLines()
    text = "\n".join(" ".join(line.splitlines()) for line in lines) + "\n"
    filename = f"evidence-export-{report['generatedAt'].strftime('%Y%m%d-%H%M')}.md"
    return send_file(
        BytesIO(text.encode()), mimetype="text/markdown", as_attachment=True, download_name=filename
    )
