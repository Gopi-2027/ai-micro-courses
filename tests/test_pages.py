import re
from pathlib import Path

from sqlalchemy import event

from app.extensions import db
from app.models import AuditLog, Course, CourseStatus, OutlineDraft, User
from common import approved, course, publish, quiz, quizDraft, see, send, signin, uid, visitor


def testPagesFitPhones(app):
    assert 'name="viewport"' in signin(app, "learner").get("/").get_data(as_text=True)


def testPagesUseFewQueriesHoweverManyCourses(app):
    counted = []
    with app.app_context():
        event.listen(db.engine, "before_cursor_execute", lambda *parts: counted.append(1))
    clients = [
        (signin(app, name), url)
        for name, url in [
            ("sponsor", "/analytics/"),
            ("admin", "/analytics/export"),
            ("sponsor", "/"),
            ("designer", "/"),
            ("admin", "/"),
            ("learner", "/"),
            ("learner", "/courses/"),
            ("admin", "/courses/"),
        ]
    ]

    def measure():
        counts = []
        for client, url in clients:
            counted.clear()
            assert client.get(url).status_code == 200
            counts.append(len(counted))
        return counts

    def add(amount):
        for i in range(amount):
            mids = approved(app, title=f"Course {i}")[1]
            quiz(app, mids[0])

    add(2)
    few = measure()
    add(8)
    assert measure() == few
    assert max(few) <= 25


def testErrorPagesAreFriendly(app):
    client = signin(app, "learner")
    for code, response in [
        (404, client.get("/nothing")),
        (400, client.post("/profile/", data={})),
        (405, client.get("/logout")),
        (413, client.post("/profile/", data={"csrf": "t", "goals": "x" * 6_000_000})),
    ]:
        page = response.get_data(as_text=True)
        assert response.status_code == code
        assert "Go to the start page" in page and "Log out" in page and "favicon.svg" in page
    page = visitor(app).get("/nothing").get_data(as_text=True)
    assert "Go to the start page" in page and "Log out" not in page
    assert client.get("/static/images/favicon.svg").mimetype == "image/svg+xml"

    def failedSave():
        db.session.add(User(name="Twin", email="learner@example.com", passwordHash="x"))
        db.session.commit()

    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.view_functions["dashboard.home"] = failedSave
    response = client.get("/")
    page = response.get_data(as_text=True)
    assert response.status_code == 500 and "Log out" in page
    assert "Content-Security-Policy" in response.headers


def testEveryFieldHasALabel(app):
    cid, mids = approved(app)
    draft = quizDraft(app, mids[0])
    quiz(app, mids[1])
    with app.app_context():
        outline = OutlineDraft(
            courseId=cid, modulesJson=[{"title": "T", "summary": "S"}], createdById=uid("designer")
        )
        db.session.add(outline)
        db.session.commit()
        outlineId = outline.id
    for name, url in [
        ("admin", "/admin/users"),
        ("admin", "/courses/new"),
        ("admin", f"/courses/{cid}"),
        ("admin", f"/courses/{cid}/materials"),
        ("admin", f"/courses/{cid}/modules/{mids[0]}/edit"),
        ("admin", f"/courses/{cid}/outline/{outlineId}"),
        ("admin", f"/courses/{cid}/modules/{mids[0]}/quiz/{draft}"),
        ("sponsor", f"/courses/{cid}"),
        ("learner", "/profile/"),
        ("learner", f"/courses/{cid}/ask"),
        ("learner", "/password"),
    ]:
        page = see(app, name, url)
        linked = set(re.findall(r'<label for="(\w+)"', page))
        for tag in re.findall(r"<(?:input|select|textarea)[^>]*>", page):
            if 'type="hidden"' in tag or 'type="radio"' in tag:
                continue
            own = re.search(r' id="(\w+)"', tag)
            assert "aria-label" in tag or own.group(1) in linked, (url, tag)
        assert len(re.findall(r"<h1", page)) == 1
        assert "style=" not in page


def testReviewStatusHasItsOwnColour(app):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    assert 'class="pill review"' in see(app, "designer", f"/courses/{cid}")
    assert ".pill.review" in Path("app/static/css/style.css").read_text()


def testNothingIsLoadedFromOtherSites(app):
    for part in [*Path("app/templates").rglob("*.html"), *Path("app/static").rglob("*.*")]:
        text = part.read_text().replace('xmlns="http://www.w3.org/2000/svg"', "")
        assert "//fonts" not in text and "http" not in text


def testLongListsArePaged(app):
    admin = signin(app, "admin")
    with app.app_context():
        db.session.add_all([AuditLog(action=f"step{i}") for i in range(150)])
        db.session.add_all(
            [
                User(name=f"Person {i:03}", email=f"p{i}@example.com", passwordHash="x")
                for i in range(60)
            ]
        )
        db.session.add_all(
            [Course(title=f"Title {i:03}", createdById=uid("designer")) for i in range(60)]
        )
        db.session.commit()
    assert "Page 1 of 2" in admin.get("/admin/audit-log").get_data(as_text=True)
    assert "step0<" in admin.get("/admin/audit-log?page=2").get_data(as_text=True)
    assert "Page 2 of 2" in admin.get("/admin/users?page=2").get_data(as_text=True)
    assert "Title 000" in admin.get("/courses/?page=2").get_data(as_text=True)


def testEachRoleGetsItsOwnDashboard(app):
    approved(app, title="Shown")
    course(app, title="Waiting", status=CourseStatus.REVIEW)
    course(app, title="Hidden", status=CourseStatus.DRAFT, owner="designer2")
    for name, seen, unseen in [
        ("learner", ["Shown", "Recommended next step"], ["Waiting", "Hidden"]),
        ("designer", ["Shown", "Waiting", "+ New course"], ["Hidden"]),
        ("designer2", ["Hidden", "+ New course"], ["Shown", "Waiting"]),
        ("sponsor", ["Shown", "Waiting", "Awaiting your review"], ["Hidden", "+ New course"]),
        ("admin", ["Shown", "Waiting", "Hidden", "learner2", "publishCourse"], []),
    ]:
        page = see(app, name, "/")
        for word in seen:
            assert word in page, (name, word)
        for word in unseen:
            assert word not in page, (name, word)


def testPeopleAreToldWhatHappened(app):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    assert "Course approved and published" in publish(signin(app, "sponsor"), cid).get_data(
        as_text=True
    )
    page = send(signin(app, "designer"), f"/courses/{cid}/outline/generate", topic="T").get_data(
        as_text=True
    )
    assert "came from the built-in template, not the AI" in page
    fields = {
        "name": "A",
        "email": "admin@example.com",
        "password": "long enough",
        "role": "learner",
    }
    admin = signin(app, "admin")
    for change, message in [
        ({}, "already exists"),
        ({"name": ""}, "A name of up to 120"),
        ({"email": "a"}, "full email address"),
        ({"password": "nine char"}, "at least 10 characters"),
        ({"name": "B", "email": "b@example.com", "password": "ten charac"}, "User B created"),
    ]:
        assert message in send(admin, "/admin/users", **{**fields, **change}).get_data(as_text=True)
    with app.app_context():
        target = uid("B")
    for password, message in [
        ("nine char", "at least 10 characters"),
        ("ten charac", "Password reset for B"),
    ]:
        assert message in send(
            admin, f"/admin/users/{target}/password", password=password
        ).get_data(as_text=True)
    assert "do not have permission" in send(
        signin(app, "learner"), "/admin/users", **fields
    ).get_data(as_text=True)
    hidden = course(app, status=CourseStatus.DRAFT, owner="designer2")[0]
    page = (
        signin(app, "designer")
        .get(f"/courses/{hidden}/ask", follow_redirects=True)
        .get_data(as_text=True)
    )
    assert "do not have access to this course" in page
    page = (
        signin(app, "designer")
        .get(f"/courses/{hidden}", follow_redirects=True)
        .get_data(as_text=True)
    )
    assert "You cannot open that course" in page
