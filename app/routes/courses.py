from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models import (
    LEVELS,
    Course,
    CourseStatus,
    DraftStatus,
    Module,
    ModuleCompletion,
    OutlineDraft,
    QuizDraft,
    ReviewComment,
    Role,
    logAction,
)
from app.routes.auth import rolesRequired
from app.services.live import content, fingerprint, liveCopy, onlyLive, visible

bp = Blueprint("courses", __name__, url_prefix="/courses")


def getCourseOr404(courseId):
    course = db.session.get(Course, courseId)
    if course is None:
        abort(404)
    return course


def canEditCourse(course):
    if current_user.role == Role.ADMIN:
        return True
    return current_user.role == Role.DESIGNER and course.createdById == current_user.id


def canReview(course):
    return current_user.role == Role.SPONSOR or canEditCourse(course)


def reopenReview(course):
    if course.status != CourseStatus.PUBLISHED:
        return
    course.status = CourseStatus.REVIEW
    logAction(current_user, "returnToReview", course.title)
    flash(
        "This change needs sponsor approval. Learners keep the version approved earlier until then.",
        "success",
    )


def nextPlace(course):
    return course.modules[-1].orderIndex + 1 if course.modules else 0


def unpublished(course):
    if course.status == CourseStatus.PUBLISHED:
        return bool(course.live) and content(course) != course.live
    return course.status == CourseStatus.DRAFT


def readCourse(form):
    return {
        "title": form.get("title", "").strip(),
        "description": form.get("description", "").strip(),
        "level": form.get("level", LEVELS[0]),
    }


def courseProblem(fields):
    if not fields["title"] or len(fields["title"]) > 200:
        return "Enter a title of up to 200 characters."
    if fields["level"] not in LEVELS:
        return "Choose one of the listed levels."
    return None


def readModule(form):
    return {"title": form.get("title", "").strip(), "content": form.get("content", "").strip()}


@bp.route("/")
@login_required
def listCourses():
    if current_user.role == Role.LEARNER:
        courses = onlyLive().paginate(per_page=50)
        return render_template(
            "courses/list.html", courses=courses, shown=[liveCopy(c) for c in courses]
        )
    query = Course.query.options(joinedload(Course.creator)).order_by(Course.id.desc())
    if current_user.role == Role.DESIGNER:
        query = query.filter_by(createdById=current_user.id)
    courses = query.paginate(per_page=50)
    return render_template("courses/list.html", courses=courses, shown=courses.items)


@bp.route("/new", methods=["GET", "POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN)
def newCourse():
    if request.method == "POST":
        fields = readCourse(request.form)
        problem = courseProblem(fields)
        if problem:
            flash(problem, "error")
            return render_template("courses/form.html", course=None, fields=fields)

        course = Course(**fields, status=CourseStatus.DRAFT, createdById=current_user.id)
        db.session.add(course)
        logAction(current_user, "createCourse", course.title)
        db.session.commit()
        flash("Course created as draft.", "success")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    return render_template("courses/form.html", course=None, fields={})


@bp.route("/<int:courseId>")
@login_required
def viewCourse(courseId):
    course = getCourseOr404(courseId)
    page = visible(course)

    if page is None:
        flash("You cannot open that course.", "error")
        return redirect(url_for("courses.listCourses"))

    if current_user.role == Role.LEARNER:
        done = {row.moduleId for row in ModuleCompletion.query.filter_by(userId=current_user.id)}
        return render_template("courses/learner.html", page=page, done=done)

    outlineDrafts = (
        OutlineDraft.query.filter_by(courseId=course.id, status=DraftStatus.DRAFT)
        .order_by(OutlineDraft.version.desc())
        .all()
    )
    quizDrafts = {
        draft.moduleId: draft
        for draft in QuizDraft.query.filter(
            QuizDraft.moduleId.in_([m.id for m in page.modules]),
            QuizDraft.status == DraftStatus.DRAFT,
        ).order_by(QuizDraft.version)
    }

    return render_template(
        "courses/detail.html",
        course=course,
        page=page,
        canEdit=canEditCourse(course),
        canSubmit=canEditCourse(course) and unpublished(course),
        outlineDrafts=outlineDrafts,
        quizDrafts=quizDrafts,
        seen=fingerprint(content(course)),
    )


@bp.route("/<int:courseId>/edit", methods=["GET", "POST"])
@login_required
def editCourse(courseId):
    course = getCourseOr404(courseId)
    if not canEditCourse(course):
        flash("You do not have permission to edit this course.", "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    if request.method == "POST":
        fields = readCourse(request.form)
        problem = courseProblem(fields)
        if problem:
            flash(problem, "error")
            return render_template("courses/form.html", course=course, fields=fields)
        for name, value in fields.items():
            setattr(course, name, value)
        if db.session.is_modified(course):
            logAction(current_user, "editCourse", course.title)
            reopenReview(course)
            db.session.commit()
            flash("Course updated.", "success")
        else:
            flash("Nothing was changed.", "success")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    return render_template("courses/form.html", course=course, fields=content(course))


@bp.route("/<int:courseId>/submit", methods=["POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN)
def submitCourse(courseId):
    course = getCourseOr404(courseId)
    if not canEditCourse(course):
        abort(403)

    if not unpublished(course):
        flash("There is nothing new to submit.", "error")
    elif not course.modules:
        flash("Add at least one module before submitting for review.", "error")
    else:
        course.status = CourseStatus.REVIEW
        logAction(current_user, "submitCourseForReview", course.title)
        db.session.commit()
        flash("Course submitted for sponsor review.", "success")
    return redirect(url_for("courses.viewCourse", courseId=course.id))


@bp.route("/<int:courseId>/publish", methods=["POST"])
@rolesRequired(Role.SPONSOR)
def publishCourse(courseId):
    course = getCourseOr404(courseId)
    shown = content(course)
    problem = None
    if course.status != CourseStatus.REVIEW:
        problem = "Only a course in review can be approved or sent back."
    elif not shown["modules"]:
        problem = "A course needs at least one module before it can be published."
    elif request.form.get("seen") != fingerprint(shown):
        problem = "The course changed after you opened it. Check it again, then approve."
    if problem:
        flash(problem, "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    course.live = shown
    course.status = CourseStatus.PUBLISHED
    for material in course.materials:
        if material.removed:
            db.session.delete(material)
    commentText = request.form.get("comment", "").strip()
    if commentText:
        db.session.add(
            ReviewComment(
                courseId=course.id,
                authorId=current_user.id,
                comment=commentText,
                decision="approved",
            )
        )
    logAction(current_user, "publishCourse", course.title)
    db.session.commit()
    flash("Course approved and published.", "success")
    return redirect(url_for("courses.viewCourse", courseId=course.id))


def sendBack(course, action, done):
    commentText = request.form.get("comment", "").strip()
    if not commentText:
        flash("A comment for the course designer is required.", "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    course.status = CourseStatus.DRAFT
    db.session.add(
        ReviewComment(
            courseId=course.id,
            authorId=current_user.id,
            comment=commentText,
            decision="rejected",
        )
    )
    logAction(current_user, action, course.title)
    db.session.commit()
    flash(done, "success")
    return redirect(url_for("courses.viewCourse", courseId=course.id))


@bp.route("/<int:courseId>/reject", methods=["POST"])
@rolesRequired(Role.SPONSOR)
def rejectCourse(courseId):
    course = getCourseOr404(courseId)
    if course.status != CourseStatus.REVIEW:
        flash("Only a course in review can be approved or sent back.", "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))
    return sendBack(course, "rejectCourse", "Course sent back to draft with feedback.")


@bp.route("/<int:courseId>/unpublish", methods=["POST"])
@rolesRequired(Role.SPONSOR)
def unpublishCourse(courseId):
    course = getCourseOr404(courseId)
    if liveCopy(course) is None:
        flash("That course is not published.", "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))
    if request.form.get("comment", "").strip():
        course.live = None
    return sendBack(
        course, "unpublishCourse", "Course taken offline. Learners can no longer open it."
    )


@bp.route("/<int:courseId>/modules/new", methods=["GET", "POST"])
@login_required
def newModule(courseId):
    course = getCourseOr404(courseId)
    if not canEditCourse(course):
        flash("You do not have permission to add modules to this course.", "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    if request.method == "POST":
        fields = readModule(request.form)
        if not fields["title"] or len(fields["title"]) > 200:
            flash("Enter a module title of up to 200 characters.", "error")
            return render_template(
                "courses/module-form.html", course=course, module=None, fields=fields
            )

        db.session.add(Module(**fields, courseId=course.id, orderIndex=nextPlace(course)))
        logAction(current_user, "createModule", f"{course.title} / {fields['title']}")
        reopenReview(course)
        db.session.commit()
        flash("Module added.", "success")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    return render_template("courses/module-form.html", course=course, module=None, fields={})


def getModuleOr404(course, moduleId):
    module = next((m for m in course.modules if m.id == moduleId), None)
    if module is None:
        abort(404)
    return module


@bp.route("/<int:courseId>/modules/<int:moduleId>/edit", methods=["GET", "POST"])
@login_required
def editModule(courseId, moduleId):
    course = getCourseOr404(courseId)
    module = getModuleOr404(course, moduleId)
    if not canEditCourse(course):
        flash("You do not have permission to edit this module.", "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    if request.method == "POST":
        fields = readModule(request.form)
        if not fields["title"] or len(fields["title"]) > 200:
            flash("Enter a module title of up to 200 characters.", "error")
            return render_template(
                "courses/module-form.html", course=course, module=module, fields=fields
            )
        module.title = fields["title"]
        module.content = fields["content"]
        if db.session.is_modified(module):
            logAction(current_user, "editModule", f"{course.title} / {module.title}")
            reopenReview(course)
            db.session.commit()
            flash("Module updated.", "success")
        else:
            flash("Nothing was changed.", "success")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    fields = {"title": module.title, "content": module.content}
    return render_template("courses/module-form.html", course=course, module=module, fields=fields)


@bp.route("/<int:courseId>/modules/<int:moduleId>/up", methods=["POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN)
def raiseModule(courseId, moduleId):
    course = getCourseOr404(courseId)
    if not canEditCourse(course):
        abort(403)
    module = getModuleOr404(course, moduleId)
    order = list(course.modules)
    place = order.index(module)
    if place:
        order.insert(place - 1, order.pop(place))
        for i, m in enumerate(order):
            m.orderIndex = i
        logAction(current_user, "moveModule", f"{course.title} / {module.title}")
        reopenReview(course)
        db.session.commit()
    return redirect(url_for("courses.viewCourse", courseId=course.id))


@bp.route("/<int:courseId>/modules/<int:moduleId>/remove", methods=["POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN)
def removeModule(courseId, moduleId):
    course = getCourseOr404(courseId)
    if not canEditCourse(course):
        abort(403)
    module = getModuleOr404(course, moduleId)
    module.removed = True
    logAction(current_user, "removeModule", f"{course.title} / {module.title}")
    reopenReview(course)
    db.session.commit()
    flash("Module removed.", "success")
    return redirect(url_for("courses.viewCourse", courseId=course.id))


@bp.route("/<int:courseId>/modules/<int:moduleId>/complete", methods=["POST"])
@rolesRequired(Role.LEARNER)
def completeModule(courseId, moduleId):
    page = visible(getCourseOr404(courseId))
    module = next((m for m in page.modules if m.id == moduleId), None) if page else None
    if module is None:
        abort(404)

    if not ModuleCompletion.query.filter_by(userId=current_user.id, moduleId=moduleId).first():
        db.session.add(ModuleCompletion(userId=current_user.id, moduleId=moduleId))
        logAction(current_user, "completeModule", f"{page.title} / {module.title}")
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
        flash("Marked as complete.", "success")

    return redirect(url_for("courses.viewCourse", courseId=courseId))
