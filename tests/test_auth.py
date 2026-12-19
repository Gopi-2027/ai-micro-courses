from pathlib import Path

import pytest

from app import demo
from app.extensions import db
from app.factory import createApp
from app.models import (
    CourseStatus,
    LoginAttempt,
    Material,
    Module,
    OutlineDraft,
    QuizDraft,
    Role,
    User,
)
from common import course, login, quizDraft, run, send, signin, uid, upload, visitor


def testLoginPageShowsSeededAccounts(app):
    assert "@example.com" not in app.test_client().get("/login").get_data(as_text=True)
    app.config["DEMO"] = True
    page = app.test_client().get("/login").get_data(as_text=True)
    for email in [
        "learner@example.com",
        "coursedesigner@example.com",
        "reviewer@example.com",
        "admin@example.com",
    ]:
        assert email in page
    assert "Test@123" in page


def testWrongPasswordIsRefused(app):
    client = visitor(app)
    page = send(client, "/login", email="learner@example.com", password="wrong").get_data(
        as_text=True
    )
    assert "Invalid email or password" in page
    assert client.get("/").status_code == 302


def testLoginIsLimitedAfterManyFailures(app):
    client = visitor(app)
    codes = [
        send(client, "/login", email="learner@example.com", password="x").status_code
        for _ in range(20)
    ]
    assert 429 in codes


def testLoginIsBlockedThenOpensAgain(app):
    client = visitor(app)
    assert [login(client, "learner@example.com", "x") for _ in range(6)] == [200] * 5 + [429]
    assert login(client, "learner@example.com", "pw") == 429
    assert login(visitor(app), "learner@example.com", "pw", "10.0.0.9") == 302
    with app.app_context():
        for attempt in LoginAttempt.query.all():
            attempt.createdAt = attempt.createdAt.replace(year=2020)
        db.session.commit()
    assert login(client, "learner@example.com", "pw") == 302


def testOneAddressCannotTryManyAccounts(app):
    client = visitor(app)
    codes = [login(client, f"person{i}@example.com", "x") for i in range(32)]
    assert codes[:30] == [200] * 30
    assert codes[30:] == [429, 429]


def testManyAddressesCannotGuessOneAccount(app):
    client = visitor(app)
    codes = [login(client, "admin@example.com", "x", f"10.0.0.{i}") for i in range(52)]
    assert codes[50:] == [429, 429]


def testRightPasswordClearsTheCount(app):
    for _ in range(3):
        client = visitor(app)
        assert [login(client, "learner@example.com", p) for p in ["x", "x", "x", "pw"]] == [
            200,
            200,
            200,
            302,
        ]


@pytest.mark.parametrize("email", [email for _, email, _ in demo.ACCOUNTS])
def testPublishedPasswordOnlyWorksInTheDemo(app, email):
    with app.app_context():
        user = User.query.filter_by(email=email).first() or User(
            name="Demo", email=email, role=Role.ADMIN
        )
        user.setPassword(demo.PASSWORD)
        db.session.add(user)
        db.session.commit()
    assert login(visitor(app), email, demo.PASSWORD) == 200
    app.config["DEMO"] = True
    assert login(visitor(app), email, demo.PASSWORD) == 302


def testDemoOnlyAnswersOnThisComputer(app):
    app.config["DEMO"] = True
    client = app.test_client()
    assert client.get("/login").status_code == 200
    assert client.get("/login", headers={"Host": "courses.example.org"}).status_code == 403


def testDemoIsOffUnlessTheLocalLauncherTurnsItOn(app):
    assert not createApp().config["DEMO"]
    assert createApp(demoMode=True).config["DEMO"]
    assert "demoMode=True" in Path("run.py").read_text()


@pytest.mark.parametrize(
    "fields",
    [
        {"name": ""},
        {"name": "x" * 121},
        {"email": "nope"},
        {"email": "a b@example.com"},
        {"password": "short"},
        {"role": "owner"},
        {"email": "admin@example.com"},
    ],
)
def testBadAccountDetailsAreRefused(app, fields):
    good = {
        "name": "Person",
        "email": "person@example.com",
        "password": "long enough",
        "role": "learner",
    }
    admin = signin(app, "admin")
    with app.app_context():
        before = User.query.count()
    send(admin, "/admin/users", **{**good, **fields})
    with app.app_context():
        assert User.query.count() == before
    send(admin, "/admin/users", **good)
    with app.app_context():
        assert User.query.count() == before + 1


def testSafetyHeadersAndCookie(app):
    response = signin(app, "learner").get("/")
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    assert "unsafe" not in response.headers["Content-Security-Policy"]
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"
    cookie = (
        visitor(app)
        .post("/login", data={"csrf": "t", "email": "learner@example.com", "password": "pw"})
        .headers["Set-Cookie"]
    )
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Expires" in cookie


def testChangingThePasswordEndsOtherSessions(app):
    here, there = signin(app, "learner"), signin(app, "learner")
    fields = {"current": "pw", "password": "a longer one", "repeat": "a longer one"}
    for bad in [
        {"current": "no"},
        {"password": "short", "repeat": "short"},
        {"repeat": "different one"},
    ]:
        send(here, "/password", **{**fields, **bad})
        assert there.get("/").status_code == 200
    send(here, "/password", **fields)
    assert here.get("/").status_code == 200
    assert there.get("/").status_code == 302
    assert login(visitor(app), "learner@example.com", "pw") == 200
    assert login(visitor(app), "learner@example.com", "a longer one") == 302


def testDisabledAccountIsShutOut(app):
    learner, admin = signin(app, "learner"), signin(app, "admin")
    with app.app_context():
        target, own = uid("learner"), uid("admin")
    send(admin, f"/admin/users/{target}/access")
    assert learner.get("/").status_code == 302
    assert login(visitor(app), "learner@example.com", "pw") == 200
    send(admin, f"/admin/users/{target}/access")
    assert login(visitor(app), "learner@example.com", "pw") == 302
    send(admin, f"/admin/users/{own}/access")
    assert admin.get("/admin/users").status_code == 200


def testAdminCanResetAPassword(app):
    learner = signin(app, "learner")
    with app.app_context():
        target = uid("learner")
    for name in ["learner", "designer", "sponsor"]:
        send(signin(app, name), f"/admin/users/{target}/password", password="taken over now")
        send(signin(app, name), f"/admin/users/{target}/access")
    assert learner.get("/").status_code == 200
    send(signin(app, "admin"), f"/admin/users/{target}/password", password="short")
    assert learner.get("/").status_code == 200
    send(signin(app, "admin"), f"/admin/users/{target}/password", password="brand new one")
    assert learner.get("/").status_code == 302
    assert login(visitor(app), "learner@example.com", "brand new one") == 302


def testUnknownEmailTakesAsLongAsAKnownOne(app, monkeypatch):
    checked = []
    real = User.checkPassword
    monkeypatch.setattr(
        User, "checkPassword", lambda user, password: checked.append(1) or real(user, password)
    )
    login(visitor(app), "nobody@example.com", "x")
    login(visitor(app), "learner@example.com", "x")
    assert len(checked) == 2


def testOnlineLauncherNeedsASecret(tmp_path):
    code = "import wsgi; print(wsgi.app.config['SESSION_COOKIE_SECURE'], wsgi.app.config['DEMO'])"
    for settings in [{}, {"SECRET_KEY": "short"}]:
        assert (
            "RuntimeError: Set SECRET_KEY"
            in run("-c", tmp_path, code, PYTHONPATH=".", **settings).stderr
        )
    assert run("-c", tmp_path, code, PYTHONPATH=".", SECRET_KEY="x" * 40).stdout.split() == [
        "True",
        "False",
    ]


def testLogoutNeedsAForm(app):
    client = signin(app, "learner")
    assert client.get("/logout").status_code == 405
    assert client.get("/").status_code == 200
    send(client, "/logout")
    assert client.get("/").status_code == 302


def testMismatchedAddressesAreRefused(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    other = course(app, status=CourseStatus.DRAFT, title="Other")[0]
    draft = quizDraft(app, mids[0])
    upload(app, cid, "Budgets plan spending.")
    with app.app_context():
        outline = OutlineDraft(
            courseId=cid, modulesJson=[{"title": "T", "summary": "S"}], createdById=uid("designer")
        )
        db.session.add(outline)
        db.session.commit()
        outlineId = outline.id
        mat = Material.query.one().id
    client = signin(app, "designer")
    pages = [
        (f"/courses/{other}/outline/{outlineId}", f"/courses/{cid}/outline/{outlineId}"),
        (
            f"/courses/{other}/modules/{mids[0]}/quiz/{draft}",
            f"/courses/{cid}/modules/{mids[0]}/quiz/{draft}",
        ),
        (
            f"/courses/{cid}/modules/{mids[1]}/quiz/{draft}",
            f"/courses/{cid}/modules/{mids[0]}/quiz/{draft}",
        ),
        (f"/courses/{other}/materials/{mat}", f"/courses/{cid}/materials/{mat}"),
        (f"/courses/{other}/modules/{mids[0]}/edit", f"/courses/{cid}/modules/{mids[0]}/edit"),
        ("/courses/99", f"/courses/{cid}"),
        ("/courses/99/ask", f"/courses/{cid}/ask"),
        ("/courses/99/edit", f"/courses/{cid}/edit"),
        (f"/courses/{cid}/outline/99", f"/courses/{cid}"),
        (f"/courses/{cid}/modules/{mids[0]}/quiz", f"/courses/{cid}/materials"),
    ]
    for wrong, right in pages:
        assert client.get(wrong).status_code == 404, wrong
        assert client.get(right).status_code == 200, right
    for url in [
        f"/courses/{other}/modules/{mids[0]}/quiz/generate",
        f"/courses/{other}/modules/{mids[0]}/quiz/{draft}/approve",
        f"/courses/{cid}/modules/{mids[1]}/quiz/{draft}/approve",
        f"/courses/{cid}/modules/{mids[1]}/quiz/{draft}/reject",
        f"/courses/{other}/outline/{outlineId}/approve",
        f"/courses/{other}/outline/{outlineId}/reject",
        f"/courses/{other}/materials/{mat}/delete",
        f"/courses/{other}/modules/{mids[0]}/remove",
    ]:
        refused = send(
            client,
            url,
            title="T",
            summary="S",
            comment="c",
            questionText="Q",
            option0=["a", "b"],
            correctIndex0="0",
        )
        assert refused.status_code in (403, 404), url
    assert send(signin(app, "admin"), "/admin/users/99/access").status_code == 404
    with app.app_context():
        assert [d.status for d in [*OutlineDraft.query.all(), *QuizDraft.query.all()]] == [
            "draft",
            "draft",
        ]
        assert Material.query.count() == 1
        assert Module.query.filter(Module.removed.isnot(True)).count() == 4


def testSessionsLastEightHours(app):
    assert app.config["PERMANENT_SESSION_LIFETIME"].total_seconds() == 8 * 3600


def testEnablingAnAccountDoesNotReviveOldSessions(app):
    learner, admin = signin(app, "learner"), signin(app, "admin")
    with app.app_context():
        target = uid("learner")
    for _ in range(2):
        send(admin, f"/admin/users/{target}/access")
    assert learner.get("/").status_code == 302
    assert signin(app, "learner").get("/").status_code == 200
