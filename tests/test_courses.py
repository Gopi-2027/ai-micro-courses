import re

import pytest

from app.extensions import db
from app.models import (
    AuditLog,
    ChatLog,
    Course,
    CourseStatus,
    LearnerProfile,
    Material,
    Module,
    OutlineDraft,
    QuizDraft,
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
    status,
    uid,
    upload,
    visitor,
)


def testEditingPublishedContentNeedsReviewAgain(app):
    cid, mids = course(app)
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/edit",
        title="Changed",
        content="New text",
    )
    assert status(app, cid) == CourseStatus.REVIEW


def testDraftCannotBePublished(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    send(signin(app, "sponsor"), f"/courses/{cid}/publish")
    assert status(app, cid) == CourseStatus.DRAFT


def testUploadSendsCourseBackToReview(app):
    cid = course(app)[0]
    send(
        signin(app, "designer"),
        f"/courses/{cid}/materials",
        title="Notes",
        pastedText="Budgets plan spending.",
    )
    assert status(app, cid) == CourseStatus.REVIEW


def testQuizApprovalSendsCourseBackToReview(app):
    cid, mids = course(app)
    draftId = quizDraft(app, mids[0])
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/quiz/{draftId}/approve",
        questionText="Q",
        option0=["a", "b"],
        correctIndex0="1",
    )
    assert status(app, cid) == CourseStatus.REVIEW


def testEditDuringReviewIsNotPublishedUnseen(app):
    cid, mids = course(app, status=CourseStatus.REVIEW)
    sponsor = signin(app, "sponsor")
    sponsor.get(f"/courses/{cid}")
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/edit",
        title="T",
        content="never reviewed",
    )
    send(sponsor, f"/courses/{cid}/publish")
    assert "never reviewed" not in signin(app, "learner").get(f"/courses/{cid}").get_data(
        as_text=True
    )


def testBlankTitlesAreRefused(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    client = signin(app, "designer")
    send(client, f"/courses/{cid}/edit", title=" ")
    send(client, f"/courses/{cid}/modules/{mids[0]}/edit", title=" ")
    with app.app_context():
        assert db.session.get(Course, cid).title
        assert db.session.get(Module, mids[0]).title


def testUnchangedSaveKeepsCoursePublished(app):
    cid = course(app)[0]
    send(
        signin(app, "designer"),
        f"/courses/{cid}/edit",
        title="Finance",
        description="budgets and cash flow",
        level="Beginner",
    )
    assert status(app, cid) == CourseStatus.PUBLISHED


def testSponsorMustSeeTheLatestContent(app):
    cid, mids = course(app, status=CourseStatus.REVIEW)
    sponsor = signin(app, "sponsor")
    old = (
        sponsor.get(f"/courses/{cid}")
        .get_data(as_text=True)
        .split('name="seen" value="')[1]
        .split('"')[0]
    )
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/edit",
        title="T",
        content="new text",
    )
    assert "changed after you opened it" in send(
        sponsor, f"/courses/{cid}/publish", seen=old
    ).get_data(as_text=True)
    assert status(app, cid) == CourseStatus.REVIEW
    publish(sponsor, cid)
    assert status(app, cid) == CourseStatus.PUBLISHED


def testLearnersKeepTheApprovedVersionDuringReview(app):
    cid, mids = approved(app)
    designer = signin(app, "designer")
    send(
        designer,
        f"/courses/{cid}/edit",
        title="Secret title",
        description="Secret text",
        level="Advanced",
    )
    send(
        designer,
        f"/courses/{cid}/modules/{mids[0]}/edit",
        title="Secret module",
        content="Secret text",
    )
    send(designer, f"/courses/{cid}/modules/new", title="Secret extra", content="Secret text")
    assert status(app, cid) == CourseStatus.REVIEW
    for url in ["/", "/courses/", f"/courses/{cid}", f"/courses/{cid}/ask"]:
        page = see(app, "learner", url)
        assert "Finance" in page
        assert "Secret" not in page
    assert "Secret module" in see(app, "sponsor", f"/courses/{cid}")
    assert "Learners still see the version approved earlier" in see(
        app, "designer", f"/courses/{cid}"
    )
    publish(signin(app, "sponsor"), cid)
    assert "Secret module" in see(app, "learner", f"/courses/{cid}")


def testSentBackEditsStayPrivate(app):
    cid, mids = approved(app)
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/edit",
        title="Secret",
        content="Secret",
    )
    send(signin(app, "sponsor"), f"/courses/{cid}/reject", comment="Not yet")
    assert status(app, cid) == CourseStatus.DRAFT
    page = see(app, "learner", f"/courses/{cid}")
    assert "Finance 0" in page
    assert "Secret" not in page
    assert "Not yet" not in page


def testQuizUnderReviewIsNotGivenToLearners(app):
    cid, mids = course(app, status=CourseStatus.REVIEW)
    quiz(app, mids[0])
    publish(signin(app, "sponsor"), cid)
    draft = quizDraft(app, mids[0])
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/quiz/{draft}/approve",
        questionText="Unseen question",
        option0=["a", "b"],
        correctIndex0="1",
    )
    page = see(app, "learner", f"/courses/{cid}/modules/{mids[0]}/quiz")
    assert "Budgets?" in page
    assert "Unseen question" not in page
    publish(signin(app, "sponsor"), cid)
    assert "Unseen question" in see(app, "learner", f"/courses/{cid}/modules/{mids[0]}/quiz")


def testRemovedModuleStaysUntilApproved(app):
    cid, mids = approved(app)
    send(signin(app, "designer"), f"/courses/{cid}/modules/{mids[1]}/remove")
    assert "Finance 1" not in see(app, "designer", f"/courses/{cid}")
    learner = signin(app, "learner")
    assert "Finance 1" in learner.get(f"/courses/{cid}").get_data(as_text=True)
    assert send(learner, f"/courses/{cid}/modules/{mids[1]}/complete").status_code == 200
    publish(signin(app, "sponsor"), cid)
    assert "Finance 1" not in learner.get(f"/courses/{cid}").get_data(as_text=True)
    assert send(learner, f"/courses/{cid}/modules/{mids[1]}/complete").status_code == 404


def testModulesCanBeReordered(app):
    cid, mids = course(app, status=CourseStatus.DRAFT, modules=3)
    client = signin(app, "designer")
    send(client, f"/courses/{cid}/modules/{mids[2]}/up")
    send(client, f"/courses/{cid}/modules/{mids[0]}/up")
    with app.app_context():
        assert [m.id for m in db.session.get(Course, cid).modules] == [mids[0], mids[2], mids[1]]


def testSponsorCanTakeACourseOffline(app):
    cid = approved(app)[0]
    for name in ["learner", "designer", "admin"]:
        send(signin(app, name), f"/courses/{cid}/unpublish", comment="x")
    send(signin(app, "sponsor"), f"/courses/{cid}/unpublish", comment="")
    assert "Finance 0" in see(app, "learner", f"/courses/{cid}")
    send(signin(app, "sponsor"), f"/courses/{cid}/unpublish", comment="Out of date")
    assert signin(app, "learner").get(f"/courses/{cid}").status_code == 302
    assert status(app, cid) == CourseStatus.DRAFT


def testSubmitNeedsSomethingToReview(app):
    cid = approved(app)[0]
    assert "nothing new to submit" in send(
        signin(app, "designer"), f"/courses/{cid}/submit"
    ).get_data(as_text=True)
    assert status(app, cid) == CourseStatus.PUBLISHED


def testSavingWithoutChangesNeedsNoReview(app):
    cid, mids = approved(app)
    client = signin(app, "designer")
    send(
        client,
        f"/courses/{cid}/edit",
        title="Finance",
        description="budgets and cash flow",
        level="Beginner",
    )
    send(
        client,
        f"/courses/{cid}/modules/{mids[0]}/edit",
        title="Finance 0",
        content="Budgets plan spending.",
    )
    assert status(app, cid) == CourseStatus.PUBLISHED


@pytest.mark.parametrize(
    "fields",
    [
        {"title": "   "},
        {"title": "x" * 201},
        {"title": "ok", "level": "Expert"},
    ],
)
def testBadCourseDetailsAreRefused(app, fields):
    client = signin(app, "designer")
    cid = course(app, status=CourseStatus.DRAFT)[0]
    for url in ["/courses/new", f"/courses/{cid}/edit"]:
        page = send(client, url, description="kept text", **fields).get_data(as_text=True)
        assert "kept text" in page
    with app.app_context():
        assert [c.title for c in Course.query.all()] == ["Finance"]


def testWholeJourneyIsSavedAndRecorded(app):
    admin, designer = signin(app, "admin"), signin(app, "designer")
    sponsor, learner = signin(app, "sponsor"), signin(app, "learner")
    with app.app_context():
        AuditLog.query.delete()
        db.session.commit()
    steps = []

    def step(client, url, *actions, says="", **fields):
        page = send(client, url, **fields).get_data(as_text=True)
        assert says in page, url
        steps.extend(actions)

    words = "Budgets plan future spending. Revenue minus expenses gives profit. Auditors check accounts every year."
    home = "/courses/1"
    step(
        designer,
        "/courses/new",
        "createCourse",
        says="Course created as draft",
        title="Money",
        description="About money",
        level="Advanced",
    )
    step(
        designer,
        f"{home}/edit",
        "editCourse",
        says="Course updated",
        title="Money",
        description="All about money",
        level="Advanced",
    )
    step(
        designer,
        f"{home}/modules/new",
        "createModule",
        says="Module added",
        title="First",
        content=words,
    )
    step(designer, f"{home}/modules/new", "createModule", title="Second", content=words)
    step(
        designer,
        f"{home}/modules/1/edit",
        "editModule",
        says="Module updated",
        title="Start",
        content=words,
    )
    step(designer, f"{home}/modules/2/up", "moveModule")
    step(
        designer,
        f"{home}/outline/generate",
        "generateOutlineDraft",
        says="Draft outline generated",
        topic="Tax",
        goals="file returns",
        level="Advanced",
        numModules="2",
    )
    step(
        designer,
        f"{home}/outline/1/reject",
        "rejectOutlineDraft",
        says="Draft rejected",
        comment="Too thin",
    )
    step(designer, f"{home}/outline/generate", "generateOutlineDraft", topic="Tax")
    step(
        designer,
        f"{home}/outline/2/approve",
        "approveOutlineDraft",
        says="Outline approved",
        title=["Tax", ""],
        summary=["About tax", "left out"],
    )
    step(designer, f"{home}/modules/3/remove", "removeModule", says="Module removed")
    step(
        designer,
        f"{home}/modules/1/quiz/generate",
        "generateQuizDraft",
        says="Draft quiz generated",
        numQuestions="2",
    )
    step(
        designer,
        f"{home}/modules/1/quiz/1/reject",
        "rejectQuizDraft",
        says="Quiz draft rejected",
        comment="Too easy",
    )
    step(designer, f"{home}/modules/1/quiz/generate", "generateQuizDraft")
    step(
        designer,
        f"{home}/modules/1/quiz/2/approve",
        "approveQuizDraft",
        says="Quiz approved",
        questionText="Q?",
        option0=["no", "yes"],
        correctIndex0="1",
    )
    step(
        designer,
        f"{home}/materials",
        "uploadMaterial",
        says="indexed into 1 chunk.",
        title="Notes",
        pastedText=words,
    )
    step(designer, f"{home}/materials", "uploadMaterial", title="More", pastedText="Spare text.")
    step(designer, f"{home}/materials/2/delete", "deleteMaterial", says="Material removed")
    step(designer, f"{home}/submit", "submitCourseForReview", says="submitted for sponsor review")
    step(
        sponsor, f"{home}/reject", "rejectCourse", says="sent back to draft", comment="Add a module"
    )
    step(designer, f"{home}/submit", "submitCourseForReview")
    publish(sponsor, 1)
    steps.append("publishCourse")
    step(
        learner,
        "/profile/",
        "updateLearnerProfile",
        goals="money",
        skillLevel="Advanced",
        pace="Fast",
        topicInterest="tax",
    )
    step(learner, f"{home}/modules/1/complete", "completeModule", says="Marked as complete")
    step(
        learner,
        f"{home}/modules/1/quiz/attempt",
        "attemptQuiz",
        says="Self-check result: 1/1 correct",
        answer1="1",
    )
    step(learner, f"{home}/ask", "chatbotQuery", question="what do budgets plan")
    step(
        designer,
        f"{home}/edit",
        "editCourse",
        "returnToReview",
        says="needs sponsor approval",
        title="Cash",
        description="",
        level="Beginner",
    )
    step(sponsor, f"{home}/unpublish", "unpublishCourse", says="taken offline", comment="Old")
    step(
        admin,
        "/admin/users",
        "createUser",
        says="User Person created",
        name="Person",
        email="person@example.com",
        password="long enough",
        role="sponsor",
    )
    step(admin, "/admin/users/7/access", "disableUser", says="can no longer sign in")
    step(admin, "/admin/users/7/access", "enableUser", says="can now sign in")
    step(
        admin,
        "/admin/users/7/password",
        "resetPassword",
        says="Password reset for Person",
        password="another long one",
    )
    step(
        learner,
        "/password",
        "changePassword",
        says="Password changed",
        current="pw",
        password="a longer one",
        repeat="a longer one",
    )
    step(learner, "/logout", "logout")
    assert login(visitor(app), "learner@example.com", "wrong") == 200
    assert login(visitor(app), "learner@example.com", "a longer one") == 302
    steps += ["failedLogin", "login"]

    with app.app_context():
        entries = AuditLog.query.order_by(AuditLog.id).all()
        assert [e.action for e in entries] == steps
        details = {e.action: e.details for e in entries}
        assert details["createModule"] == "Money / Second"
        assert details["attemptQuiz"] == "Start: 1/1"
        assert details["uploadMaterial"] == "Money / More (1 chunk)"
        assert details["chatbotQuery"] == "Money: fallback=False score=1.00"
        assert details["failedLogin"] == "learner@example.com"
        assert details["rejectQuizDraft"] == "v1: Too easy"
        assert all(e.actor for e in entries if e.action != "failedLogin")
        kept = db.session.get(Course, 1)
        assert (kept.title, kept.description, kept.level, kept.status, kept.live) == (
            "Cash",
            "",
            "Beginner",
            "draft",
            None,
        )
        assert [(m.title, m.orderIndex) for m in kept.modules] == [("Second", 0), ("Start", 1)]
        assert [(c.comment, c.decision) for c in reversed(kept.reviewComments)] == [
            ("Too thin", "rejected"),
            ("Outline draft v2 approved and added as modules.", "approved"),
            ('Quiz draft for "Start" rejected: Too easy', "rejected"),
            ('Quiz draft v2 for "Start" approved.', "approved"),
            ("Add a module", "rejected"),
            ("Old", "rejected"),
        ]
        profile = LearnerProfile.query.one()
        assert (profile.goals, profile.skillLevel, profile.pace, profile.topicInterest) == (
            "money",
            "Advanced",
            "Fast",
            "tax",
        )
        outline = OutlineDraft.query.filter_by(version=1).one()
        assert (outline.inputTopic, outline.inputGoals, outline.inputLevel, outline.status) == (
            "Tax",
            "file returns",
            "Advanced",
            "rejected",
        )
        assert len(outline.modulesJson) == 2


def testLengthLimits(app):
    client = signin(app, "designer")
    cid, mids = course(app, status=CourseStatus.DRAFT, modules=1)
    for size, kept in [(200, True), (201, False)]:
        title = "t" * size
        send(client, "/courses/new", title=title, level="Beginner")
        send(client, f"/courses/{cid}/modules/new", title=title)
        send(client, f"/courses/{cid}/modules/{mids[0]}/edit", title=title, content="c")
        upload(app, cid, f"Text {size}", title)
        with app.app_context():
            assert Course.query.filter_by(title=title).count() == (1 if kept else 0)
            assert Module.query.filter_by(title=title).count() == (2 if kept else 0)
            assert Material.query.filter_by(title=title).count() == (1 if kept else 0)
    for url in [f"/courses/{cid}/modules/new", f"/courses/{cid}/modules/{mids[0]}/edit"]:
        assert "kept text" in send(client, url, title=" ", content="kept text").get_data(
            as_text=True
        )
    with app.app_context():
        assert Module.query.filter_by(content="kept text").count() == 0
    publicId = course(app)[0]
    learner = signin(app, "learner")
    send(learner, f"/courses/{publicId}/ask", question="x" * 500)
    with app.app_context():
        assert ChatLog.query.count() == 1


def testReviewButtonsFollowTheStatus(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    empty = course(app, status=CourseStatus.DRAFT, modules=0, title="Empty")[0]
    submit, approve = "Submit for sponsor review", "Approve &amp; publish"
    assert submit in see(app, "designer", f"/courses/{cid}")
    assert submit not in see(app, "sponsor", f"/courses/{cid}")
    assert "at least one module" in send(
        signin(app, "designer"), f"/courses/{empty}/submit"
    ).get_data(as_text=True)
    assert status(app, empty) == CourseStatus.DRAFT
    send(signin(app, "designer"), f"/courses/{cid}/submit")
    assert submit not in see(app, "designer", f"/courses/{cid}")
    assert approve in see(app, "sponsor", f"/courses/{cid}")
    assert approve not in see(app, "admin", f"/courses/{cid}")
    publish(signin(app, "sponsor"), cid)
    assert approve not in see(app, "sponsor", f"/courses/{cid}")
    assert submit not in see(app, "designer", f"/courses/{cid}")
    for url in ["publish", "reject"]:
        page = send(signin(app, "sponsor"), f"/courses/{cid}/{url}", comment="c").get_data(
            as_text=True
        )
        assert "Only a course in review" in page
    assert status(app, cid) == CourseStatus.PUBLISHED


def testReviewersMustGiveReasons(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    quizUrl = f"/courses/{cid}/modules/{mids[0]}/quiz/{quizDraft(app, mids[0])}"
    with app.app_context():
        db.session.add(
            OutlineDraft(
                courseId=cid,
                modulesJson=[{"title": "T", "summary": "S"}],
                createdById=uid("designer"),
            )
        )
        db.session.commit()
    outlineUrl = f"/courses/{cid}/outline/1"
    client = signin(app, "designer")
    for url in [outlineUrl, quizUrl]:
        assert "comment explaining why" in send(client, f"{url}/reject", comment=" ").get_data(
            as_text=True
        )
        assert signin(app, "designer2").get(url).status_code == 302
    assert "Keep at least one module" in send(
        client, f"{outlineUrl}/approve", title="", summary=""
    ).get_data(as_text=True)
    send(client, f"{outlineUrl}/reject", comment="c")
    page = client.get(outlineUrl).get_data(as_text=True)
    assert "already rejected" in page
    assert "Approve &amp; add" not in page
    with app.app_context():
        assert QuizDraft.query.one().status == "draft"


def testPublishingKeepsTheComment(app):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    sponsor = signin(app, "sponsor")
    seen = re.search(
        r'name="seen" value="(\w+)"', sponsor.get(f"/courses/{cid}").get_data(as_text=True)
    ).group(1)
    send(sponsor, f"/courses/{cid}/publish", seen=seen, comment="Well done")
    assert "Well done" in see(app, "designer", f"/courses/{cid}")
    assert "Well done" not in see(app, "learner", f"/courses/{cid}")


def testEmptyCourseCannotGoLive(app):
    cid = course(app, status=CourseStatus.REVIEW, modules=0)[0]
    assert "at least one module" in publish(signin(app, "sponsor"), cid).get_data(as_text=True)
    assert status(app, cid) == CourseStatus.REVIEW
    page = send(signin(app, "sponsor"), f"/courses/{cid}/unpublish", comment="c").get_data(
        as_text=True
    )
    assert "That course is not published" in page
    assert status(app, cid) == CourseStatus.REVIEW


def testOnlyTheSecondReviewIsToldItIsLate(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    url = f"/courses/{cid}/modules/{mids[0]}/quiz/{quizDraft(app, mids[0])}/reject"
    client = signin(app, "designer")
    for late in [False, True]:
        page = send(client, url, comment="c").get_data(as_text=True)
        assert ("already been reviewed" in page) == late
        assert ("Quiz draft rejected" in page) != late


def testSwappedMaterialIsNotPublishedUnseen(app):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    upload(app, cid, "Budgets plan spending.", "Good")
    sponsor, designer = signin(app, "sponsor"), signin(app, "designer")
    seen = re.search(
        r'name="seen" value="(\w+)"', sponsor.get(f"/courses/{cid}").get_data(as_text=True)
    ).group(1)
    send(designer, f"/courses/{cid}/materials/1/delete")
    upload(app, cid, "Budgets plan nothing at all.", "Good")
    assert "changed after you opened it" in send(
        sponsor, f"/courses/{cid}/publish", seen=seen
    ).get_data(as_text=True)
    assert status(app, cid) == CourseStatus.REVIEW


def testAddedModulesGoLast(app):
    cid, mids = course(app, status=CourseStatus.DRAFT, modules=3)
    client = signin(app, "designer")
    for mid in mids[:2]:
        send(client, f"/courses/{cid}/modules/{mid}/remove")
    send(client, f"/courses/{cid}/outline/generate", topic="Tax")
    send(
        client, f"/courses/{cid}/outline/1/approve", title=["A", "B", "C"], summary=["a", "b", "c"]
    )
    send(client, f"/courses/{cid}/modules/new", title="D")
    with app.app_context():
        assert [m.title for m in db.session.get(Course, cid).modules] == [
            "Finance 2",
            "A",
            "B",
            "C",
            "D",
        ]
