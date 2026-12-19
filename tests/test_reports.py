import pytest

from app.extensions import db
from app.models import (
    ChatLog,
    CourseStatus,
    ModuleCompletion,
    OutlineDraft,
    QuizAttempt,
)
from common import (
    approved,
    course,
    login,
    publish,
    quiz,
    quizDraft,
    see,
    send,
    signin,
    uid,
    upload,
    visitor,
)


def export(app):
    return signin(app, "sponsor").get("/analytics/export").get_data(as_text=True)


def testExportProgressCountsEachLearner(app):
    mids = course(app)[1]
    with app.app_context():
        for name, done in [("learner", mids), ("learner2", mids[:1])]:
            for mid in done:
                db.session.add(ModuleCompletion(userId=uid(name), moduleId=mid))
        db.session.commit()
    text = signin(app, "sponsor").get("/analytics/export").get_data(as_text=True)
    assert (
        "Finance (2 modules): 2 learners, 3 of 4 possible module completions, 1 finished every module"
        in text
    )


def testExportShowsWeakQuestionAndFallbackRate(app):
    cid, mids = course(app)
    quizId = quiz(app, mids[0])
    with app.app_context():
        db.session.add(
            QuizAttempt(
                quizId=quizId, userId=uid("learner"), answersJson=[1], correctCount=0, totalCount=1
            )
        )
        for flag in [True, False, False, False]:
            db.session.add(
                ChatLog(
                    courseId=cid, userId=uid("learner"), question="q", answer="a", usedFallback=flag
                )
            )
        db.session.commit()
    text = export(app)
    assert 'weak topic: "Budgets?" - 0% correct across 1 attempt (' in text
    assert "Fallback rate: 25%" in text and ": 4 queries, 1 fallback\n" in text
    assert "0% correct, 1 attempt, too few to be sure" in see(app, "sponsor", "/analytics/")


def testAuditLogPageIsAdminOnly(app):
    assert signin(app, "admin").get("/admin/audit-log").status_code == 200
    for name in ["learner", "designer", "sponsor"]:
        assert signin(app, name).get("/admin/audit-log").status_code == 302


def testFailedLoginCannotForgeExportLines(app):
    send(
        visitor(app), "/login", email="x\n- [2026-01-01 09:00] sponsor: publishcourse", password="x"
    )
    assert "\n- [2026-01-01 09:00] sponsor: publishcourse" not in export(app)


def testSponsorExportHidesFailedLoginEmails(app):
    send(visitor(app), "/login", email="private@example.com", password="x")
    assert "private@example.com" not in export(app)


def testOnlyAdminsGetTheAuditLog(app):
    cid = approved(app)[0]
    send(signin(app, "learner"), f"/courses/{cid}/ask", question="my private question")
    login(visitor(app), "somebody@example.com", "x")
    for name, allowed in [("sponsor", False), ("admin", True)]:
        text = see(app, name, "/analytics/export")
        assert ("## Audit log" in text) == allowed
        assert ("somebody@example.com" in text) == allowed
        assert ("my private question" in text) == allowed
        assert ("View full audit log" in see(app, name, "/analytics/")) == allowed
    assert "## Quiz outcomes" in see(app, "sponsor", "/analytics/export")


@pytest.mark.parametrize("gap", ["\n", "\r", "\u2028", "\x85"])
def testExportLinesCannotBeForged(app, gap):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    fake = f"ok{gap}- [2026-01-01 00:00] admin (approved): forged"
    send(signin(app, "sponsor"), f"/courses/{cid}/reject", comment=fake)
    login(visitor(app), f"x{gap}- forged", "x")
    for line in see(app, "admin", "/analytics/export").splitlines():
        assert not line.startswith(("- [2026-01-01 00:00]", "- forged"))


def testProgressTotalsAgree(app):
    cid, mids = approved(app)
    learner = signin(app, "learner")
    for mid in mids:
        send(learner, f"/courses/{cid}/modules/{mid}/complete")
    send(signin(app, "learner2"), f"/courses/{cid}/modules/{mids[0]}/complete")
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/edit",
        title="T",
        content="changed",
    )
    text = see(app, "sponsor", "/analytics/export")
    assert "- Module completions recorded: 3" in text
    assert "2 learners, 3 of 4 possible module completions, 1 finished every module" in text


def testExportReadsExactly(app):
    cid, mids = approved(app)
    learner = signin(app, "learner")
    upload(app, cid, "Budgets plan spending.")
    for mid in mids:
        quiz(app, mid)
    publish(signin(app, "sponsor"), cid)
    for chosen in ["0", "1", "1"]:
        send(learner, f"/courses/{cid}/modules/{mids[0]}/quiz/attempt", answer1=chosen)
    assert "from the 1 material uploaded" in see(app, "learner", f"/courses/{cid}/ask")
    for question in ["what do budgets plan", "who invented money", "how many budgets"]:
        send(learner, f"/courses/{cid}/ask", question=question)
    send(learner, f"/courses/{cid}/modules/{mids[0]}/complete")
    quizDraft(app, mids[1])
    with app.app_context():
        db.session.add(
            OutlineDraft(courseId=cid, version=3, modulesJson=[], createdById=uid("designer"))
        )
        db.session.commit()
    course(app, title="Other", status=CourseStatus.DRAFT, modules=1)
    text = see(app, "sponsor", "/analytics/export")
    body = text.split("## Usage by action")[0].split("UTC\n")[1]
    assert body.splitlines() == [
        "",
        "## Courses",
        "- Draft: 1",
        "- In review: 0",
        "- Published: 1",
        "- Total modules: 3",
        "",
        "## Users",
        "- Learner: 2",
        "- Course Designer: 2",
        "- Sponsor / Reviewer: 1",
        "- Admin / Manager: 1",
        "",
        "## Material and RAG chatbot",
        "- Materials uploaded: 1",
        "- Chunks indexed: 1",
        "- Chatbot queries: 3",
        "- Fallback rate: 67%",
        "  - Finance: 3 queries, 2 fallbacks",
        "",
        "## Quiz outcomes",
        "- Finance 0 v1: 3 attempts, avg score 33%",
        '  - weak topic: "Budgets?" - 33% correct across 3 attempts (too few attempts to be sure)',
        "- Finance 1 v1: no attempts yet",
        "",
        "## Progress",
        "- Module completions recorded: 1",
        "  - Finance (2 modules): 1 learner, 1 of 2 possible module completions, 0 finished every module",
        "",
    ]
    assert "- Attempt quiz: 3\n" in text
    assert "- Outline v3 for Finance: draft, source template\n" in text
    assert "- Quiz v1 for Finance 1: draft, source template\n" in text
    assert "] learner: attemptQuiz Finance 0: 0/1\n" in see(app, "admin", "/analytics/export")
    page = see(app, "admin", "/analytics/")
    for part in [
        "67% (2 of 3)",
        "33% correct, 3 attempts, too few to be sure",
        "Draft: 1",
        "Learner: 2",
        "Sponsor / Reviewer: 1",
        "<td>Attempt quiz</td>",
        "<td>Chatbot query</td>",
    ]:
        assert part in page
    assert "attemptQuiz" not in page
