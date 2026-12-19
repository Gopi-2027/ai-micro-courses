import re

import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (
    Module,
    ModuleCompletion,
    Quiz,
    QuizAttempt,
    QuizDraft,
    QuizQuestion,
)
from common import course, quiz, send, signin, together, uid


def testQuizChangeKeepsOldQuizAndAttempts(app):
    cid, mids = course(app)
    oldId = quiz(app, mids[0])
    with app.app_context():
        db.session.add(
            QuizAttempt(
                quizId=oldId, userId=uid("learner"), answersJson=[0], correctCount=1, totalCount=1
            )
        )
        draft = QuizDraft(moduleId=mids[0], questionsJson=[], createdById=uid("designer"))
        db.session.add(draft)
        db.session.commit()
        draftId = draft.id
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/quiz/{draftId}/approve",
        questionText="Cash flow?",
        option0=["in and out", "nothing"],
        correctIndex0="0",
    )
    with app.app_context():
        module = db.session.get(Module, mids[0])
        assert [q.version for q in module.quizzes] == [2, 1]
        assert module.quiz.questions[0].questionText == "Cash flow?"
        assert QuizAttempt.query.one().quizId == oldId


def testQuizScoreCountsOnlyRightAnswers(app):
    cid, mids = course(app)
    quiz(app, mids[0])
    client = signin(app, "learner")
    with app.app_context():
        field = f"answer{QuizQuestion.query.one().id}"
    for choice in ["0", "1"]:
        send(client, f"/courses/{cid}/modules/{mids[0]}/quiz/attempt", **{field: choice})
    with app.app_context():
        assert [a.correctCount for a in QuizAttempt.query.order_by(QuizAttempt.id)] == [1, 0]


def testCompletionIsStoredOnce(app):
    mids = course(app)[1]
    with app.app_context():
        db.session.add_all(
            [ModuleCompletion(userId=uid("learner"), moduleId=mids[0]) for _ in range(2)]
        )
        with pytest.raises(IntegrityError):
            db.session.commit()


def testQuizVersionIsUnique(app):
    mids = course(app)[1]
    with app.app_context():
        db.session.add_all([Quiz(moduleId=mids[0], version=1) for _ in range(2)])
        with pytest.raises(IntegrityError):
            db.session.commit()


def testAnswersToOldQuizAreNotScoredAsNextVersion(app):
    cid, mids = course(app)
    quiz(app, mids[0])
    client = signin(app, "learner")
    page = client.get(f"/courses/{cid}/modules/{mids[0]}/quiz").get_data(as_text=True)
    field = re.search(r'name="(answer\d+)"', page).group(1)
    with app.app_context():
        question = QuizQuestion(questionText="Other?", optionsJson=["a", "b"], correctIndex=0)
        db.session.add(Quiz(moduleId=mids[0], version=2, questions=[question]))
        db.session.commit()
    send(client, f"/courses/{cid}/modules/{mids[0]}/quiz/attempt", **{field: "0"})
    with app.app_context():
        assert not QuizAttempt.query.filter_by(correctCount=0).count()


def testSameClickTwiceIsStoredOnce(busyApp):
    cid, mids = course(busyApp)
    codes = together(
        [signin(busyApp, "learner") for _ in range(8)],
        lambda c: send(c, f"/courses/{cid}/modules/{mids[0]}/complete"),
    )
    assert set(codes) == {200}
    with busyApp.app_context():
        assert ModuleCompletion.query.count() == 1


def testOldQuizAnswersAreNotMarked(app):
    cid, mids = course(app, modules=1)
    quiz(app, mids[0])
    learner = signin(app, "learner")
    url = f"/courses/{cid}/modules/{mids[0]}/quiz/attempt"
    for fields in [{}, {"answer999": "0"}, {"answer1": "x"}]:
        assert "Answer every question" in send(learner, url, **fields).get_data(as_text=True)
    with app.app_context():
        assert QuizAttempt.query.count() == 0
    send(learner, url, answer1="0")
    with app.app_context():
        assert QuizAttempt.query.one().correctCount == 1


def testLastAttemptBelongsToTheShownQuiz(app):
    cid, mids = course(app, modules=1)
    quiz(app, mids[0])
    learner = signin(app, "learner")
    url = f"/courses/{cid}/modules/{mids[0]}/quiz"
    assert "Your last attempt" not in learner.get(url).get_data(as_text=True)
    assert "Quiz: 1 question<" in learner.get(f"/courses/{cid}").get_data(as_text=True)
    page = send(learner, f"{url}/attempt", answer1="0").get_data(as_text=True)
    assert "Your last attempt: 1/1 (100%)" in page
    assert "correct answer" in page and 'pill approved">your answer' in page
    page = send(learner, f"{url}/attempt", answer1="1").get_data(as_text=True)
    assert 'pill rejected">your answer' in page and "correct answer" in page
    with app.app_context():
        db.session.add(
            Quiz(
                moduleId=mids[0],
                version=2,
                questions=[
                    QuizQuestion(questionText="Next?", optionsJson=["a", "b"], correctIndex=1),
                ],
            )
        )
        db.session.commit()
    page = learner.get(url).get_data(as_text=True)
    assert "Your last attempt" not in page
    assert "correct answer" not in page and "your answer" not in page
    assert "v1 &middot; 0/1" in page and "v1 &middot; 1/1" in page
