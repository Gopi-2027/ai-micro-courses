import os
import re
import subprocess
import sys
from threading import Barrier, Thread
from types import SimpleNamespace

from app.extensions import db
from app.models import (
    ChatLog,
    Course,
    CourseStatus,
    DraftStatus,
    Module,
    Quiz,
    QuizDraft,
    QuizQuestion,
    Role,
    User,
)
from app.services import generator, rag

PEOPLE = [
    ("learner", Role.LEARNER),
    ("learner2", Role.LEARNER),
    ("designer", Role.DESIGNER),
    ("designer2", Role.DESIGNER),
    ("sponsor", Role.SPONSOR),
    ("admin", Role.ADMIN),
]


def uid(name):
    return User.query.filter_by(name=name).one().id


def course(
    app,
    status=CourseStatus.PUBLISHED,
    owner="designer",
    modules=2,
    level="Beginner",
    title="Finance",
):
    with app.app_context():
        c = Course(
            title=title,
            description="budgets and cash flow",
            level=level,
            status=status,
            createdById=uid(owner),
        )
        c.modules = [
            Module(title=f"{title} {i}", content="Budgets plan spending.", orderIndex=i)
            for i in range(modules)
        ]
        db.session.add(c)
        db.session.commit()
        return c.id, [m.id for m in c.modules]


def quiz(app, moduleId):
    with app.app_context():
        q = Quiz(
            moduleId=moduleId,
            version=1,
            questions=[
                QuizQuestion(
                    questionText="Budgets?",
                    optionsJson=["plan", "nothing"],
                    correctIndex=0,
                    orderIndex=0,
                ),
            ],
        )
        db.session.add(q)
        db.session.commit()
        return q.id


def signin(app, name):
    client = app.test_client()
    with client.session_transaction() as s:
        s["csrf"] = "t"
    client.post("/login", data={"email": f"{name}@example.com", "password": "pw", "csrf": "t"})
    return client


def send(client, url, **fields):
    return client.post(url, data={"csrf": "t", **fields}, follow_redirects=True)


def publish(client, courseId):
    page = client.get(f"/courses/{courseId}").get_data(as_text=True)
    seen = re.search(r'name="seen" value="(\w+)"', page)
    return send(client, f"/courses/{courseId}/publish", seen=seen.group(1) if seen else "")


def status(app, courseId):
    with app.app_context():
        return db.session.get(Course, courseId).status


def chunk(text):
    return SimpleNamespace(text=text, material=SimpleNamespace(title="Notes"))


def visitor(app):
    client = app.test_client()
    with client.session_transaction() as s:
        s["csrf"] = "t"
    return client


def login(client, email, password, address="127.0.0.1"):
    return client.post(
        "/login",
        data={"csrf": "t", "email": email, "password": password},
        environ_base={"REMOTE_ADDR": address},
    ).status_code


def quizDraft(app, moduleId, state=DraftStatus.DRAFT):
    with app.app_context():
        draft = QuizDraft(
            moduleId=moduleId,
            status=state,
            createdById=uid("designer"),
            questionsJson=[
                {"question": "2+2?", "options": ["3", "5", "4", "6"], "correctIndex": 2}
            ],
        )
        db.session.add(draft)
        db.session.commit()
        return draft.id


def together(clients, act):
    gate = Barrier(len(clients))
    codes = []

    def run(client):
        gate.wait()
        codes.append(act(client).status_code)

    threads = [Thread(target=run, args=(c,)) for c in clients]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return codes


def approved(app, **fields):
    cid, mids = course(app, status=CourseStatus.REVIEW, **fields)
    publish(signin(app, "sponsor"), cid)
    return cid, mids


def see(app, name, url):
    return signin(app, name).get(url).get_data(as_text=True)


def upload(app, courseId, text, title="Notes"):
    return send(
        signin(app, "designer"), f"/courses/{courseId}/materials", title=title, pastedText=text
    )


def run(script, folder, *parts, **settings):
    keep = {k: v for k, v in os.environ.items() if k not in ("SECRET_KEY", "ai_apikey")}
    return subprocess.run(
        [sys.executable, script, *parts],
        capture_output=True,
        text=True,
        env={**keep, "DATABASE_URL": f"sqlite:///{folder}/own.db", **settings},
    )


MEANINGS = [
    {"own", "asset", "belong"},
    {"debt", "liability", "owe"},
    {"balance", "sheet"},
    {"holiday", "leave", "vacation"},
]


def meaningOf(text):
    said = set(rag.terms(text.split(" | ")[-1]))
    found = [float(len(said & {rag.terms(w)[0] for w in group})) for group in MEANINGS] + [0.1]
    length = sum(n * n for n in found) ** 0.5
    return [n / length for n in found] + [0.0] * (generator.WIDTH - len(found))


def ask(app, cid, question):
    page = send(signin(app, "learner"), f"/courses/{cid}/ask", question=question).get_data(
        as_text=True
    )
    with app.app_context():
        return page, ChatLog.query.order_by(ChatLog.id.desc()).first()
