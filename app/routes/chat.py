from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import defer

from app.extensions import db
from app.models import ChatLog, MaterialChunk, logAction
from app.routes.courses import getCourseOr404
from app.services import chat
from app.services.live import visible

bp = Blueprint("chat", __name__, url_prefix="/courses")

LONGEST = 500


@bp.route("/<int:courseId>/ask", methods=["GET", "POST"])
@login_required
def ask(courseId):
    page = visible(getCourseOr404(courseId))
    if page is None:
        flash("You do not have access to this course's chatbot.", "error")
        return redirect(url_for("courses.listCourses"))

    if request.method == "POST":
        question = request.form.get("question", "").strip()
        if not question or len(question) > LONGEST:
            flash(f"Enter a question of up to {LONGEST} characters.", "error")
            return redirect(url_for("chat.ask", courseId=page.id))

        chunks = (
            MaterialChunk.query.filter(
                MaterialChunk.courseId == page.id, MaterialChunk.materialId.in_(page.materials)
            )
            .options(defer(MaterialChunk.text))
            .all()
        )
        reply = chat.answer(chunks, question)

        db.session.add(
            ChatLog(
                courseId=page.id,
                userId=current_user.id,
                question=question,
                answer=reply["answer"],
                usedFallback=reply["usedFallback"],
                topScore=reply["topScore"],
                matchedMaterialTitle=reply["matchedMaterialTitle"],
            )
        )
        logAction(
            current_user,
            "chatbotQuery",
            f"{page.title}: fallback={reply['usedFallback']} score={reply['topScore']:.2f} {reply['error']}".strip(),
        )
        db.session.commit()
        if reply["error"] and reply["usedFallback"]:
            flash(
                "The AI was not fully available just now, so only matching words were checked. Try again in a moment.",
                "error",
            )
        return redirect(url_for("chat.ask", courseId=page.id))

    history = (
        ChatLog.query.filter_by(courseId=page.id, userId=current_user.id)
        .order_by(ChatLog.id.desc())
        .paginate(per_page=20)
    )
    return render_template("courses/chat.html", course=page, history=history, longest=LONGEST)
