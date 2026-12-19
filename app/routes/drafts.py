from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models import (
    LEVELS,
    Course,
    DraftStatus,
    Module,
    OutlineDraft,
    Quiz,
    QuizAttempt,
    QuizDraft,
    QuizQuestion,
    ReviewComment,
    Role,
    logAction,
    nextVersion,
)
from app.routes.auth import rolesRequired
from app.routes.courses import canEditCourse, canReview, getCourseOr404, nextPlace, reopenReview
from app.services import generator
from app.services.live import visible

TEMPLATENOTE = "ai_apikey is not set, so this draft came from the built-in template, not the AI."
BUSYNOTE = (
    "The AI model was overloaded after several tries, "
    "so this draft came from the built-in template instead."
)


def templateUsed(action, label, output):
    if output.get("busy"):
        logAction(current_user, action, f"{label}: AI overloaded, template used")
        db.session.commit()
        flash(BUSYNOTE, "info")
    else:
        flash(TEMPLATENOTE, "info")


def failed(action, label, error):
    logAction(current_user, action, f"{label}: {error}")
    db.session.commit()
    cause = "AI generation failed" if current_app.config["APIKEY"] else "No draft could be made"
    flash(f"{cause}: {error}. No draft was saved.", "error")


bp = Blueprint("drafts", __name__, url_prefix="/courses")


def getOr404(model, objId):
    obj = db.session.get(model, objId)
    if obj is None:
        abort(404)
    return obj


def claim(draft, decision):
    taken = (
        type(draft)
        .query.filter_by(id=draft.id, status=DraftStatus.DRAFT)
        .update({"status": decision})
    )
    if not taken:
        flash("This draft has already been reviewed.", "error")
    return taken


def readQuiz(form):
    return [
        {
            "question": text.strip(),
            "options": [o.strip() for o in form.getlist(f"option{i}")],
            "correctIndex": form.get(f"correctIndex{i}", -1, type=int),
        }
        for i, text in enumerate(form.getlist("questionText"))
        if text.strip()
    ]


def dropBlanks(question):
    options = question["options"]
    chosen = question["correctIndex"]
    kept = 0 <= chosen < len(options) and options[chosen]
    return {
        **question,
        "options": [o for o in options if o],
        "correctIndex": sum(bool(o) for o in options[:chosen]) if kept else -1,
    }


@bp.route("/<int:courseId>/outline/generate", methods=["POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN)
def generateOutline(courseId):
    course = getOr404(Course, courseId)
    if not canEditCourse(course):
        flash("You do not have permission to generate content for this course.", "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    topic = request.form.get("topic", "").strip()[:200] or course.title
    goals = request.form.get("goals", "").strip()[:1000]
    level = request.form.get("level")
    if level not in LEVELS:
        level = course.level
    try:
        numModules = max(1, min(8, int(request.form.get("numModules", 4))))
    except ValueError:
        numModules = 4

    try:
        made = generator.generateOutline(topic, goals, level, numModules)
    except generator.FAILURES as error:
        failed("generateOutlineFailed", course.title, error)
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    draft = OutlineDraft(
        courseId=course.id,
        version=nextVersion(OutlineDraft, courseId=course.id),
        source=made["source"],
        inputTopic=topic,
        inputGoals=goals,
        inputLevel=level,
        modulesJson=made["modules"],
        createdById=current_user.id,
    )
    db.session.add(draft)
    db.session.flush()
    logAction(
        current_user, "generateOutlineDraft", f"{course.title} v{draft.version} ({made['source']})"
    )
    db.session.commit()
    flash("Draft outline generated - review it before it becomes real modules.", "success")
    if made["source"] == "template":
        templateUsed("generateOutlineBusy", course.title, made)
    return redirect(url_for("drafts.reviewOutline", courseId=course.id, draftId=draft.id))


@bp.route("/<int:courseId>/outline/<int:draftId>")
@login_required
def reviewOutline(courseId, draftId):
    draft = getOr404(OutlineDraft, draftId)
    if draft.courseId != courseId:
        abort(404)
    if not canReview(draft.course):
        flash("You do not have permission to review this draft.", "error")
        return redirect(url_for("courses.viewCourse", courseId=courseId))
    return render_template("courses/outline-draft.html", draft=draft, course=draft.course)


@bp.route("/<int:courseId>/outline/<int:draftId>/approve", methods=["POST"])
@login_required
def approveOutline(courseId, draftId):
    draft = getOr404(OutlineDraft, draftId)
    if draft.courseId != courseId or not canReview(draft.course):
        abort(403)

    course = draft.course
    pairs = zip(request.form.getlist("title"), request.form.getlist("summary"))
    modules = [(title.strip()[:200], summary.strip()) for title, summary in pairs if title.strip()]
    if not modules:
        flash("Keep at least one module with a title before approving.", "error")
        return redirect(url_for("drafts.reviewOutline", courseId=courseId, draftId=draft.id))

    if not claim(draft, DraftStatus.APPROVED):
        return redirect(url_for("courses.viewCourse", courseId=courseId))

    nextOrder = nextPlace(course)
    for i, (title, summary) in enumerate(modules):
        db.session.add(
            Module(courseId=course.id, title=title, content=summary, orderIndex=nextOrder + i)
        )

    reopenReview(course)
    db.session.add(
        ReviewComment(
            courseId=course.id,
            authorId=current_user.id,
            comment=f"Outline draft v{draft.version} approved and added as modules.",
            decision="approved",
        )
    )
    logAction(current_user, "approveOutlineDraft", f"{course.title} v{draft.version}")
    db.session.commit()
    flash("Outline approved - modules have been added to the course.", "success")
    return redirect(url_for("courses.viewCourse", courseId=course.id))


@bp.route("/<int:courseId>/outline/<int:draftId>/reject", methods=["POST"])
@login_required
def rejectOutline(courseId, draftId):
    draft = getOr404(OutlineDraft, draftId)
    if draft.courseId != courseId or not canReview(draft.course):
        abort(403)

    commentText = request.form.get("comment", "").strip()
    if not commentText:
        flash("A comment explaining why the draft was rejected is required.", "error")
        return redirect(url_for("drafts.reviewOutline", courseId=courseId, draftId=draft.id))

    if not claim(draft, DraftStatus.REJECTED):
        return redirect(url_for("courses.viewCourse", courseId=courseId))

    db.session.add(
        ReviewComment(
            courseId=courseId,
            authorId=current_user.id,
            comment=commentText,
            decision="rejected",
        )
    )
    logAction(current_user, "rejectOutlineDraft", f"v{draft.version}: {commentText}")
    db.session.commit()
    flash("Draft rejected. Generate a new draft when ready.", "success")
    return redirect(url_for("courses.viewCourse", courseId=courseId))


@bp.route("/<int:courseId>/modules/<int:moduleId>/quiz/generate", methods=["POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN)
def generateQuiz(courseId, moduleId):
    module = getOr404(Module, moduleId)
    if module.courseId != courseId or module.removed:
        abort(404)
    if not canEditCourse(module.course):
        flash("You do not have permission to generate a quiz for this module.", "error")
        return redirect(url_for("courses.viewCourse", courseId=courseId))

    try:
        numQuestions = max(1, min(6, int(request.form.get("numQuestions", 3))))
    except ValueError:
        numQuestions = 3

    try:
        made = generator.generateQuiz(
            module.title, module.content, numQuestions, module.course.level
        )
    except generator.FAILURES as error:
        failed("generateQuizFailed", module.title, error)
        return redirect(url_for("courses.viewCourse", courseId=courseId))

    draft = QuizDraft(
        moduleId=module.id,
        version=nextVersion(QuizDraft, moduleId=module.id),
        source=made["source"],
        questionsJson=made["questions"],
        createdById=current_user.id,
    )
    db.session.add(draft)
    db.session.flush()
    logAction(
        current_user, "generateQuizDraft", f"{module.title} v{draft.version} ({made['source']})"
    )
    db.session.commit()
    flash("Draft quiz generated - review the questions before publishing.", "success")
    if made["source"] == "template":
        templateUsed("generateQuizBusy", module.title, made)
    return redirect(
        url_for("drafts.reviewQuiz", courseId=courseId, moduleId=module.id, draftId=draft.id)
    )


@bp.route("/<int:courseId>/modules/<int:moduleId>/quiz/<int:draftId>")
@login_required
def reviewQuiz(courseId, moduleId, draftId):
    draft = getOr404(QuizDraft, draftId)
    if draft.moduleId != moduleId or draft.module.courseId != courseId or draft.module.removed:
        abort(404)
    if not canReview(draft.module.course):
        flash("You do not have permission to review this draft.", "error")
        return redirect(url_for("courses.viewCourse", courseId=courseId))
    return render_template(
        "courses/quiz-draft.html",
        draft=draft,
        module=draft.module,
        course=draft.module.course,
        questions=draft.questionsJson,
    )


@bp.route("/<int:courseId>/modules/<int:moduleId>/quiz/<int:draftId>/approve", methods=["POST"])
@login_required
def approveQuiz(courseId, moduleId, draftId):
    draft = getOr404(QuizDraft, draftId)
    if draft.moduleId != moduleId or draft.module.courseId != courseId or draft.module.removed:
        abort(404)
    if not canReview(draft.module.course):
        abort(403)

    module = draft.module
    entered = readQuiz(request.form)
    try:
        questions = generator.checkQuiz([dropBlanks(q) for q in entered])
    except ValueError as error:
        flash(f"Quiz not approved: {error}.", "error")
        return render_template(
            "courses/quiz-draft.html",
            draft=draft,
            module=module,
            course=module.course,
            questions=entered or draft.questionsJson,
        )

    if not claim(draft, DraftStatus.APPROVED):
        return redirect(url_for("courses.viewCourse", courseId=courseId))

    db.session.add(
        Quiz(
            moduleId=module.id,
            sourceDraftId=draft.id,
            version=nextVersion(Quiz, moduleId=module.id),
            questions=[
                QuizQuestion(
                    questionText=q["question"],
                    optionsJson=q["options"],
                    correctIndex=q["correctIndex"],
                    orderIndex=i,
                )
                for i, q in enumerate(questions)
            ],
        )
    )

    reopenReview(module.course)
    db.session.add(
        ReviewComment(
            courseId=module.courseId,
            authorId=current_user.id,
            comment=f'Quiz draft v{draft.version} for "{module.title}" approved.',
            decision="approved",
        )
    )
    logAction(current_user, "approveQuizDraft", f"{module.title} v{draft.version}")
    db.session.commit()
    flash("Quiz approved and attached to the module.", "success")
    return redirect(url_for("courses.viewCourse", courseId=courseId))


@bp.route("/<int:courseId>/modules/<int:moduleId>/quiz/<int:draftId>/reject", methods=["POST"])
@login_required
def rejectQuiz(courseId, moduleId, draftId):
    draft = getOr404(QuizDraft, draftId)
    if draft.moduleId != moduleId or draft.module.courseId != courseId or draft.module.removed:
        abort(404)
    if not canReview(draft.module.course):
        abort(403)

    commentText = request.form.get("comment", "").strip()
    if not commentText:
        flash("A comment explaining why the draft was rejected is required.", "error")
        return redirect(
            url_for("drafts.reviewQuiz", courseId=courseId, moduleId=moduleId, draftId=draft.id)
        )

    if not claim(draft, DraftStatus.REJECTED):
        return redirect(url_for("courses.viewCourse", courseId=courseId))

    db.session.add(
        ReviewComment(
            courseId=courseId,
            authorId=current_user.id,
            comment=f'Quiz draft for "{draft.module.title}" rejected: {commentText}',
            decision="rejected",
        )
    )
    logAction(current_user, "rejectQuizDraft", f"v{draft.version}: {commentText}")
    db.session.commit()
    flash("Quiz draft rejected. Generate a new draft when ready.", "success")
    return redirect(url_for("courses.viewCourse", courseId=courseId))


def shownQuiz(courseId, moduleId):
    page = visible(getCourseOr404(courseId))
    module = next((m for m in page.modules if m.id == moduleId), None) if page else None
    if module is None or module.quizId is None:
        abort(404)
    return page, module, db.session.get(Quiz, module.quizId)


@bp.route("/<int:courseId>/modules/<int:moduleId>/quiz")
@login_required
def viewQuiz(courseId, moduleId):
    page, module, quiz = shownQuiz(courseId, moduleId)
    myAttempts = []
    lastAttempt = None
    if current_user.role == Role.LEARNER:
        myAttempts = (
            QuizAttempt.query.join(Quiz)
            .options(joinedload(QuizAttempt.quiz))
            .filter(Quiz.moduleId == moduleId, QuizAttempt.userId == current_user.id)
            .order_by(QuizAttempt.id.desc())
            .all()
        )
        lastAttempt = next((a for a in myAttempts if a.quizId == quiz.id), None)

    return render_template(
        "courses/quiz.html",
        module=module,
        course=page,
        quiz=quiz,
        myAttempts=myAttempts,
        lastAttempt=lastAttempt,
    )


@bp.route("/<int:courseId>/modules/<int:moduleId>/quiz/attempt", methods=["POST"])
@rolesRequired(Role.LEARNER)
def attemptQuiz(courseId, moduleId):
    module, quiz = shownQuiz(courseId, moduleId)[1:]
    answers = [request.form.get(f"answer{q.id}", type=int) for q in quiz.questions]
    if None in answers:
        flash(
            "Answer every question. If you did, the quiz was updated while you had it open.",
            "error",
        )
        return redirect(url_for("drafts.viewQuiz", courseId=courseId, moduleId=moduleId))

    correctCount = sum(a == q.correctIndex for a, q in zip(answers, quiz.questions))
    db.session.add(
        QuizAttempt(
            quizId=quiz.id,
            userId=current_user.id,
            answersJson=answers,
            correctCount=correctCount,
            totalCount=len(answers),
        )
    )
    logAction(current_user, "attemptQuiz", f"{module.title}: {correctCount}/{len(answers)}")
    db.session.commit()
    flash(f"Self-check result: {correctCount}/{len(answers)} correct.", "success")
    return redirect(url_for("drafts.viewQuiz", courseId=courseId, moduleId=moduleId))
