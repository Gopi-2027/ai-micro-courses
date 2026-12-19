import re
from codecs import BOM_UTF16_BE, BOM_UTF16_LE

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from pypdf import PdfReader

from app.extensions import db
from app.models import Material, MaterialChunk, Role, logAction
from app.routes.auth import rolesRequired
from app.routes.courses import canEditCourse, getCourseOr404, reopenReview
from app.services import generator
from app.services.live import liveCopy, visible
from app.services.rag import chunkText
from app.services.words import plural

bp = Blueprint("materials", __name__, url_prefix="/courses")


def readPdf(upload):
    try:
        pages = [page.extract_text() or "" for page in PdfReader(upload).pages]
    except Exception:
        return "", "Couldn't read that PDF. Try a different file or paste the text instead."
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", "\n\n".join(pages)).strip()
    if not text:
        return "", "That PDF has no text in it, so it may be a scan. Paste the text instead."
    return text, None


def readText(upload):
    raw = upload.read()
    coding = "utf-16" if raw.startswith((BOM_UTF16_LE, BOM_UTF16_BE)) else "utf-8-sig"
    try:
        text = raw.decode(coding).strip()
    except UnicodeDecodeError:
        return "", "That file isn't plain text. Save it as UTF-8 text, or paste the text instead."
    if not text:
        return "", "That file is empty."
    return text, None


def extractText(upload):
    ext = upload.filename.rsplit(".", 1)[-1].lower() if "." in upload.filename else ""
    if ext == "pdf":
        return readPdf(upload)
    if ext in ("txt", "md"):
        return readText(upload)
    return "", "Unsupported file type. Use .txt, .md or .pdf, or paste the text instead."


def problemWith(course, title, text):
    if not title or len(title) > 200:
        return "Enter a title of up to 200 characters."
    if not text:
        return "Upload a file or paste some text."
    if "\x00" in text:
        return "That text contains unreadable characters. Paste the text instead."
    if len(text) > current_app.config["MAX_CONTENT_LENGTH"]:
        return "That material is too long. Split it into smaller files."
    if (
        Material.query.filter_by(courseId=course.id, rawText=text)
        .filter(Material.removed.isnot(True))
        .first()
    ):
        return "This course already has that material."
    return None


def unready(course):
    live = liveCopy(course)
    return (
        db.session.query(MaterialChunk.id, MaterialChunk.text, Material.title)
        .join(Material)
        .filter(
            Material.courseId == course.id,
            MaterialChunk.vector.is_(None),
            db.or_(Material.removed.isnot(True), Material.id.in_(live.materials if live else [])),
        )
    )


def embedChunks(course, waiting):
    chunks = waiting.order_by(db.func.random()).all()
    vectors = []
    problem = ""
    try:
        for vector in generator.embed(
            [f"title: {c.title} | text: {c.text}" for c in chunks], generator.PATIENCE
        ):
            vectors.append(vector)
    except generator.FAILURES as error:
        problem = f" ({error})"
        flash(
            f"Meaning search is not ready for all of that text yet{problem}. Word matching still works.",
            "error",
        )
    refused = vectors.count(None)
    if refused:
        problem = f", {refused} refused{problem}"
        flash(
            f"Chunks Google's AI could not read: {refused}. The chatbot finds these by matching words.",
            "error",
        )
    for chunk, vector in zip(chunks, vectors):
        if vector:
            MaterialChunk.query.filter_by(id=chunk.id).update({"vector": vector.tobytes()})
    ready = len(vectors) - refused
    logAction(
        current_user,
        "prepareSearch",
        f"{course.title}: {ready} of {plural(len(chunks), 'chunk')}{problem}",
    )
    db.session.commit()


@bp.route("/<int:courseId>/materials", methods=["GET", "POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN, Role.SPONSOR)
def materials(courseId):
    course = getCourseOr404(courseId)
    canEdit = canEditCourse(course)
    if visible(course) is None or (request.method == "POST" and not canEdit):
        flash("You do not have permission to manage material for this course.", "error")
        return redirect(url_for("courses.viewCourse", courseId=course.id))

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        upload = request.files.get("file")
        if upload and upload.filename:
            filename = upload.filename.replace("\\", "/").rsplit("/", 1)[-1][-255:]
            text, problem = extractText(upload)
        else:
            filename = "(pasted text)"
            text, problem = request.form.get("pastedText", "").strip(), None

        problem = problem or problemWith(course, title, text)
        if problem:
            flash(problem, "error")
            return redirect(url_for("materials.materials", courseId=course.id))

        material = Material(
            courseId=course.id,
            title=title,
            filename=filename,
            rawText=text,
            uploadedById=current_user.id,
        )
        material.chunks = [
            MaterialChunk(courseId=course.id, chunkIndex=i, text=chunk)
            for i, chunk in enumerate(chunkText(text))
        ]
        db.session.add(material)
        logAction(
            current_user,
            "uploadMaterial",
            f"{course.title} / {title} ({plural(len(material.chunks), 'chunk')})",
        )
        reopenReview(course)
        db.session.commit()
        flash(
            f"Material uploaded and indexed into {plural(len(material.chunks), 'chunk')}.",
            "success",
        )
        if current_app.config["APIKEY"]:
            embedChunks(course, unready(course).filter(Material.id == material.id))
        return redirect(url_for("materials.materials", courseId=course.id))

    rows = (
        db.session.query(Material, db.func.count(MaterialChunk.id))
        .outerjoin(Material.chunks)
        .filter(Material.courseId == course.id, Material.removed.isnot(True))
        .options(db.joinedload(Material.uploadedBy))
        .group_by(Material.id)
        .order_by(Material.id)
        .all()
    )
    waiting = unready(course).count() if current_app.config["APIKEY"] else 0
    return render_template(
        "courses/materials.html", course=course, rows=rows, canEdit=canEdit, waiting=waiting
    )


@bp.route("/<int:courseId>/materials/prepare", methods=["POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN)
def prepareSearch(courseId):
    course = getCourseOr404(courseId)
    if not canEditCourse(course):
        abort(403)
    if current_app.config["APIKEY"]:
        embedChunks(course, unready(course))
    return redirect(url_for("materials.materials", courseId=course.id))


@bp.route("/<int:courseId>/materials/<int:materialId>")
@rolesRequired(Role.DESIGNER, Role.ADMIN, Role.SPONSOR)
def readMaterial(courseId, materialId):
    course = getCourseOr404(courseId)
    material = db.session.get(Material, materialId)
    if (
        visible(course) is None
        or material is None
        or material.courseId != course.id
        or material.removed
    ):
        abort(404)
    return render_template("courses/material-text.html", course=course, material=material)


@bp.route("/<int:courseId>/materials/<int:materialId>/delete", methods=["POST"])
@rolesRequired(Role.DESIGNER, Role.ADMIN)
def deleteMaterial(courseId, materialId):
    course = getCourseOr404(courseId)
    if not canEditCourse(course):
        abort(403)
    material = db.session.get(Material, materialId)
    if material is None or material.courseId != course.id or material.removed:
        abort(404)

    logAction(current_user, "deleteMaterial", f"{course.title} / {material.title}")
    material.removed = True
    reopenReview(course)
    db.session.commit()
    flash("Material removed.", "success")
    return redirect(url_for("materials.materials", courseId=course.id))
