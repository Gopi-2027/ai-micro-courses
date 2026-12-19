import re
from array import array

import pytest

from app.extensions import db
from app.models import (
    Course,
    CourseStatus,
    Material,
    MaterialChunk,
    OutlineDraft,
    QuizDraft,
)
from app.services import generator
from common import course, publish, quiz, quizDraft, send, signin, status, uid, visitor

ACTIONS = [
    ("/courses/new", {"title": "N"}, "draft", ["designer", "designer2", "admin"]),
    ("/courses/1/edit", {"title": "E"}, "draft", ["designer", "admin"]),
    ("/courses/1/submit", {}, "draft", ["designer", "admin"]),
    ("/courses/1/publish", {}, "review", ["sponsor"]),
    ("/courses/1/reject", {"comment": "c"}, "review", ["sponsor"]),
    ("/courses/1/unpublish", {"comment": "c"}, "published", ["sponsor"]),
    ("/courses/1/modules/new", {"title": "M"}, "draft", ["designer", "admin"]),
    ("/courses/1/modules/1/edit", {"title": "M"}, "draft", ["designer", "admin"]),
    ("/courses/1/modules/2/up", {}, "draft", ["designer", "admin"]),
    ("/courses/1/modules/1/remove", {}, "draft", ["designer", "admin"]),
    ("/courses/1/modules/1/complete", {}, "published", ["learner"]),
    ("/courses/1/modules/1/complete", {}, "draft", []),
    ("/courses/1/outline/generate", {"topic": "T"}, "draft", ["designer", "admin"]),
    (
        "/courses/1/outline/1/approve",
        {"title": "T", "summary": "S"},
        "draft",
        ["designer", "sponsor", "admin"],
    ),
    ("/courses/1/outline/1/reject", {"comment": "c"}, "draft", ["designer", "sponsor", "admin"]),
    ("/courses/1/modules/1/quiz/generate", {}, "draft", ["designer", "admin"]),
    (
        "/courses/1/modules/1/quiz/1/approve",
        {"questionText": "Q", "option0": ["a", "b"], "correctIndex0": "0"},
        "draft",
        ["designer", "sponsor", "admin"],
    ),
    (
        "/courses/1/modules/1/quiz/1/reject",
        {"comment": "c"},
        "draft",
        ["designer", "sponsor", "admin"],
    ),
    ("/courses/1/modules/1/quiz/attempt", {"answer1": "0"}, "published", ["learner"]),
    ("/courses/1/modules/1/quiz/attempt", {"answer1": "0"}, "review", []),
    (
        "/courses/1/materials",
        {"title": "M", "pastedText": "other words"},
        "draft",
        ["designer", "admin"],
    ),
    ("/courses/1/materials/1/delete", {}, "draft", ["designer", "admin"]),
    ("/courses/1/materials/prepare", {}, "draft", ["designer", "admin"]),
    (
        "/courses/1/ask",
        {"question": "what do budgets plan"},
        "published",
        ["learner", "designer", "sponsor", "admin"],
    ),
    (
        "/courses/1/ask",
        {"question": "what do budgets plan"},
        "review",
        ["designer", "sponsor", "admin"],
    ),
    ("/profile/", {"goals": "g"}, "draft", ["learner"]),
    (
        "/admin/users",
        {"name": "P", "email": "p@example.com", "password": "long enough", "role": "admin"},
        "draft",
        ["admin"],
    ),
    ("/admin/users/2/access", {}, "draft", ["admin"]),
    ("/admin/users/2/password", {"password": "long enough"}, "draft", ["admin"]),
]


def testOnlySponsorPublishes(app):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    publish(signin(app, "admin"), cid)
    assert status(app, cid) == CourseStatus.REVIEW
    publish(signin(app, "sponsor"), cid)
    assert status(app, cid) == CourseStatus.PUBLISHED


def testDesignerCannotSeeOtherDesignersQuiz(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    quiz(app, mids[0])
    url = f"/courses/{cid}/modules/{mids[0]}/quiz"
    assert signin(app, "designer2").get(url).status_code == 404
    assert signin(app, "designer").get(url).status_code == 200


def testPostWithoutTokenIsRefused(app):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    assert signin(app, "sponsor").post(f"/courses/{cid}/publish").status_code == 400
    assert status(app, cid) == CourseStatus.REVIEW


def testLearnerCannotOpenUnpublishedQuizOrChat(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    quiz(app, mids[0])
    client = signin(app, "learner")
    assert client.get(f"/courses/{cid}/modules/{mids[0]}/quiz").status_code == 404
    assert client.get(f"/courses/{cid}/ask").status_code == 302


def testOtherDesignerCannotEditOrChat(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    client = signin(app, "designer2")
    send(client, f"/courses/{cid}/edit", title="Taken")
    with app.app_context():
        assert db.session.get(Course, cid).title == "Finance"
    assert client.get(f"/courses/{cid}/ask").status_code == 302


def testScriptInTitleIsEscaped(app):
    cid = course(app, title="<script>alert(1)</script>")[0]
    assert "<script>alert" not in signin(app, "learner").get(f"/courses/{cid}").get_data(
        as_text=True
    )


def testOnlyTheOwnerOrAdminChangesModules(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    for name in ["designer2", "sponsor", "learner"]:
        send(signin(app, name), f"/courses/{cid}/modules/{mids[1]}/remove")
        send(signin(app, name), f"/courses/{cid}/modules/{mids[1]}/up")
    with app.app_context():
        assert [m.id for m in db.session.get(Course, cid).modules] == mids


def testOtherDesignersCannotTouchDrafts(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    draft = quizDraft(app, mids[0])
    for name in ["designer2", "learner"]:
        client = signin(app, name)
        assert client.get(f"/courses/{cid}/modules/{mids[0]}/quiz/{draft}").status_code == 302
        for act in ["approve", "reject"]:
            refused = send(
                client,
                f"/courses/{cid}/modules/{mids[0]}/quiz/{draft}/{act}",
                comment="c",
                questionText="Q",
                option0=["a", "b"],
                correctIndex0="0",
            )
            assert refused.status_code == 403
        send(client, f"/courses/{cid}/modules/{mids[0]}/quiz/generate")
        send(client, f"/courses/{cid}/outline/generate", topic="T")
    with app.app_context():
        assert [d.status for d in QuizDraft.query.all()] == ["draft"]
        assert OutlineDraft.query.count() == 0


@pytest.mark.parametrize("url, fields, state, allowed", ACTIONS)
def testEachRoleCanOnlyDoItsOwnActions(app, monkeypatch, url, fields, state, allowed):
    cid, mids = course(app, status=state)
    quiz(app, mids[0])
    quizDraft(app, mids[0])
    with app.app_context():
        db.session.add(
            OutlineDraft(
                courseId=cid,
                modulesJson=[{"title": "T", "summary": "S"}],
                createdById=uid("designer"),
            )
        )
        notes = Material(courseId=cid, title="Notes", rawText="Budgets plan spending.")
        notes.chunks = [MaterialChunk(courseId=cid, chunkIndex=0, text="Budgets plan spending.")]
        db.session.add(notes)
        db.session.commit()

    def rows():
        with app.app_context():
            return {
                table.name: db.session.execute(table.select()).fetchall()
                for table in db.metadata.sorted_tables
                if table.name not in ("audit_log", "login_attempt")
            }

    if url.endswith("prepare"):
        app.config["APIKEY"] = "key"
        monkeypatch.setattr(generator, "embed", lambda texts, patience: [array("f", [1])])
    people = ["learner", "learner2", "designer", "designer2", "sponsor", "admin"]
    if "learner" in allowed:
        people.remove("learner2")
    before = rows()
    for name in [None, *(p for p in people if p not in allowed)]:
        send(signin(app, name) if name else visitor(app), url, **fields)
        assert rows() == before, name
    for name in allowed[:1]:
        client = signin(app, name)
        if url.endswith("publish") and "un" not in url:
            publish(client, cid)
        else:
            send(client, url, **fields)
        assert rows() != before, name


def testEveryPostAddressIsInTheActionList(app):
    listed = {re.sub(r"\d+", "#", url) for url, *_ in ACTIONS} | {"/login", "/logout", "/password"}
    posts = {
        re.sub(r"<[^>]+>", "#", r.rule) for r in app.url_map.iter_rules() if "POST" in r.methods
    }
    assert posts == listed


def testEveryFormNeedsItsToken(app):
    posts = [r.rule for r in app.url_map.iter_rules() if "POST" in r.methods]
    assert len(posts) == 29
    for client in [app.test_client(), signin(app, "admin"), signin(app, "learner")]:
        for rule in posts:
            url = re.sub(r"<[^>]+>", "1", rule)
            assert client.post(url, data={}).status_code == 400, url
            assert client.post(url, data={"csrf": "wrong"}).status_code == 400, url
