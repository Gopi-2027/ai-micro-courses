import socket
import time
from threading import Thread
from types import SimpleNamespace
from wsgiref.simple_server import make_server

import pytest
from google.genai import errors, types

from app.extensions import db
from app.models import (
    AuditLog,
    ChatLog,
    CourseStatus,
    DraftStatus,
    Module,
    OutlineDraft,
    Quiz,
    QuizDraft,
    QuizQuestion,
)
from app.services import generator
from common import course, publish, quiz, quizDraft, send, signin, together, uid, upload


def fakeGemini(monkeypatch, reason, text):
    response = SimpleNamespace(candidates=[SimpleNamespace(finish_reason=reason)], text=text)
    client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kwargs: response))
    calls = []

    def connect(**options):
        calls.append(options)
        return client

    monkeypatch.setattr(generator.genai, "Client", connect)
    return calls


def serverError(code):
    def broken(prompt, schema):
        raise errors.ServerError(code, {"error": {"code": code, "message": "busy"}})

    return broken


def testMalformedAiOutlineIsRejectedAndShown(app, monkeypatch):
    app.config["APIKEY"] = "key"
    monkeypatch.setattr(
        generator, "ask", lambda prompt, schema: {"modules": [{"title": "", "summary": "x"}]}
    )
    cid = course(app, status=CourseStatus.DRAFT)[0]
    page = send(
        signin(app, "designer"), f"/courses/{cid}/outline/generate", topic="Finance"
    ).get_data(as_text=True)
    assert "AI generation failed" in page
    with app.app_context():
        assert OutlineDraft.query.count() == 0


@pytest.mark.parametrize(
    "questions",
    [
        [],
        [{"question": "", "options": ["a", "b"], "correctIndex": 0}],
        [{"question": "Q", "options": ["a"], "correctIndex": 0}],
        [{"question": "Q", "options": ["a", "b"], "correctIndex": 5}],
        [{"question": "Q", "options": ["a", " "], "correctIndex": 0}],
    ],
)
def testBadQuizContentFailsCheck(questions):
    with pytest.raises(ValueError):
        generator.checkQuiz(questions)


def testApprovedDraftCannotBeRejected(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    with app.app_context():
        draft = OutlineDraft(
            courseId=cid, status=DraftStatus.APPROVED, modulesJson=[], createdById=uid("designer")
        )
        db.session.add(draft)
        db.session.commit()
        draftId = draft.id
    send(signin(app, "designer"), f"/courses/{cid}/outline/{draftId}/reject", comment="too late")
    with app.app_context():
        assert db.session.get(OutlineDraft, draftId).status == DraftStatus.APPROVED


def testEmptyQuizApprovalKeepsCurrentQuiz(app):
    cid, mids = course(app)
    quiz(app, mids[0])
    with app.app_context():
        draft = QuizDraft(moduleId=mids[0], questionsJson=[], createdById=uid("designer"))
        db.session.add(draft)
        db.session.commit()
        draftId = draft.id
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/quiz/{draftId}/approve",
        questionText="",
    )
    with app.app_context():
        assert Quiz.query.count() == 1
        assert db.session.get(QuizDraft, draftId).status == DraftStatus.DRAFT


def testGeminiReplyIsChecked(app, monkeypatch):
    with app.app_context():
        outline = '{"modules": [{"title": "T", "summary": "S"}]}'
        calls = fakeGemini(monkeypatch, types.FinishReason.STOP, outline)
        assert generator.ask("p", generator.OUTLINE)["modules"][0]["title"] == "T"
        retry = calls[0]["http_options"].retry_options
        assert retry.attempts == 3 and retry.http_status_codes == [503]
        fakeGemini(monkeypatch, types.FinishReason.MAX_TOKENS, '{"mod')
        with pytest.raises(ValueError):
            generator.ask("p", generator.OUTLINE)
        fakeGemini(monkeypatch, types.FinishReason.STOP, "")
        with pytest.raises(ValueError):
            generator.reply("p")


@pytest.mark.parametrize(
    "path, kind",
    [
        ("outline/generate", OutlineDraft),
        ("modules/{mid}/quiz/generate", QuizDraft),
    ],
)
def testOverloadedModelUsesTemplate(app, monkeypatch, path, kind):
    app.config["APIKEY"] = "key"
    monkeypatch.setattr(generator, "ask", serverError(503))
    cid, mids = course(app, status=CourseStatus.DRAFT)
    url = f"/courses/{cid}/" + path.format(mid=mids[0])
    page = send(signin(app, "designer"), url, topic="Finance").get_data(as_text=True)
    assert "overloaded" in page
    with app.app_context():
        assert kind.query.one().source == "template"
        assert AuditLog.query.filter(AuditLog.action.like("%Busy")).count() == 1


def testOtherServerErrorStillFails(app, monkeypatch):
    app.config["APIKEY"] = "key"
    monkeypatch.setattr(generator, "ask", serverError(500))
    cid, mids = course(app, status=CourseStatus.DRAFT)
    url = f"/courses/{cid}/modules/{mids[0]}/quiz/generate"
    page = send(signin(app, "designer"), url).get_data(as_text=True)
    assert "AI generation failed" in page
    with app.app_context():
        assert QuizDraft.query.count() == 0


def testApprovedQuizCannotBeRejected(app):
    cid, mids = course(app)
    draftId = quizDraft(app, mids[0], DraftStatus.APPROVED)
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/quiz/{draftId}/reject",
        comment="late",
    )
    with app.app_context():
        assert db.session.get(QuizDraft, draftId).status == DraftStatus.APPROVED


def testBlankOptionKeepsCorrectAnswer(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    draftId = quizDraft(app, mids[0])
    send(
        signin(app, "designer"),
        f"/courses/{cid}/modules/{mids[0]}/quiz/{draftId}/approve",
        questionText="2+2?",
        option0=["", "5", "4", "6"],
        correctIndex0="2",
    )
    with app.app_context():
        question = QuizQuestion.query.one()
        assert question.optionsJson[question.correctIndex] == "4"


def testDesignerCanGenerateNextQuizVersion(app):
    cid, mids = course(app, modules=1)
    quiz(app, mids[0])
    assert "quiz/generate" in signin(app, "designer").get(f"/courses/{cid}").get_data(as_text=True)


def testAiCallHasTimeout(app, monkeypatch):
    with app.app_context():
        calls = fakeGemini(monkeypatch, types.FinishReason.STOP, "ok")
        generator.reply("p")
    assert calls[0]["http_options"].timeout


def testRepeatedQuestionsAreRefused():
    with pytest.raises(ValueError):
        generator.checkQuiz([{"question": "Q", "options": ["a", "b"], "correctIndex": 0}] * 3)


@pytest.mark.parametrize(
    "options, chosen, kept, right",
    [
        (["", "5", "4", "6"], "2", ["5", "4", "6"], "4"),
        (["3", "5", "4", ""], "2", ["3", "5", "4"], "4"),
        (["", "", "4", "6"], "3", ["4", "6"], "6"),
        (["4", "5", "", "6"], "0", ["4", "5", "6"], "4"),
    ],
)
def testApprovedQuizKeepsTheChosenAnswer(app, options, chosen, kept, right):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    url = f"/courses/{cid}/modules/{mids[0]}/quiz/{quizDraft(app, mids[0])}/approve"
    send(signin(app, "designer"), url, questionText="Q?", option0=options, correctIndex0=chosen)
    with app.app_context():
        question = QuizQuestion.query.one()
        assert question.optionsJson == kept
        assert kept[question.correctIndex] == right


@pytest.mark.parametrize(
    "fields",
    [
        {"option0": ["3", "5", "", "6"], "correctIndex0": "2"},
        {"option0": ["3", "5", "4", "6"]},
        {"option0": ["3", "5", "4", "6"], "correctIndex0": "9"},
        {"option0": ["3", "", "", ""], "correctIndex0": "0"},
    ],
)
def testQuizWithoutAClearAnswerIsNotApproved(app, fields):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    url = f"/courses/{cid}/modules/{mids[0]}/quiz/{quizDraft(app, mids[0])}/approve"
    page = send(signin(app, "designer"), url, questionText="My edited wording", **fields).get_data(
        as_text=True
    )
    assert "Quiz not approved" in page
    assert "My edited wording" in page
    with app.app_context():
        assert Quiz.query.count() == 0
        assert QuizDraft.query.one().status == "draft"


def testNextQuizVersionWorksFromThePage(app):
    cid, mids = course(app, modules=1, status=CourseStatus.DRAFT)
    quiz(app, mids[0])
    client = signin(app, "designer")
    send(client, f"/courses/{cid}/modules/{mids[0]}/quiz/generate", numQuestions="1")
    send(client, f"/courses/{cid}/outline/generate", topic="Tax", numModules="1")
    page = client.get(f"/courses/{cid}").get_data(as_text=True)
    assert "awaiting review" in page
    assert "Quiz: 1 question<" in page and "1 proposed module\n" in page
    with app.app_context():
        draftId = QuizDraft.query.one().id
    send(
        client,
        f"/courses/{cid}/modules/{mids[0]}/quiz/{draftId}/approve",
        questionText="Q",
        option0=["a", "b"],
        correctIndex0="1",
    )
    with app.app_context():
        assert [q.version for q in db.session.get(Module, mids[0]).quizzes] == [2, 1]


def testDraftsMadeTogetherGetTheirOwnVersions(busyApp):
    cid = course(busyApp, status=CourseStatus.DRAFT)[0]
    codes = together(
        [signin(busyApp, "designer") for _ in range(8)],
        lambda c: send(c, f"/courses/{cid}/outline/generate", topic="Budgets"),
    )
    assert set(codes) == {200}
    with busyApp.app_context():
        assert sorted(d.version for d in OutlineDraft.query.all()) == list(range(1, 9))


def testDraftApprovedTwiceAddsModulesOnce(busyApp):
    cid = course(busyApp, status=CourseStatus.DRAFT, modules=0)[0]
    with busyApp.app_context():
        draft = OutlineDraft(courseId=cid, modulesJson=[], createdById=uid("designer"))
        db.session.add(draft)
        db.session.commit()
        draftId = draft.id
    together(
        [signin(busyApp, "designer") for _ in range(8)],
        lambda c: send(c, f"/courses/{cid}/outline/{draftId}/approve", title="T", summary="S"),
    )
    with busyApp.app_context():
        assert Module.query.count() == 1


def testSilentAiServerIsGivenUpOn(app, monkeypatch):
    server = socket.create_server(("127.0.0.1", 0))
    limit = types.HttpOptions(
        base_url=f"http://127.0.0.1:{server.getsockname()[1]}",
        timeout=500,
        retry_options=generator.RETRY.retry_options,
    )
    assert generator.RETRY.timeout == 20_000
    monkeypatch.setattr(generator, "RETRY", limit)
    monkeypatch.setattr(generator, "PATIENCE", 0.5)
    app.config["APIKEY"] = "key"
    cid = course(app, status=CourseStatus.DRAFT)[0]
    client = signin(app, "designer")
    started = time.monotonic()
    page = send(client, f"/courses/{cid}/outline/generate", topic="Budgets").get_data(as_text=True)
    server.close()
    assert "AI generation failed: the AI took too long to reply" in page
    assert time.monotonic() - started < 5


def testBusyAiIsTriedThreeTimes(app, monkeypatch):
    def busy(request, respond):
        asked.append(1)
        respond("503 Busy", [])
        return []

    asked = []
    server = make_server("127.0.0.1", 0, busy)
    Thread(target=server.serve_forever, daemon=True).start()
    limit = types.HttpOptions(
        base_url=f"http://127.0.0.1:{server.server_port}",
        timeout=generator.RETRY.timeout,
        retry_options=generator.RETRY.retry_options,
    )
    monkeypatch.setattr(generator, "RETRY", limit)
    app.config["APIKEY"] = "key"
    cid = course(app, status=CourseStatus.DRAFT)[0]
    page = send(
        signin(app, "designer"), f"/courses/{cid}/outline/generate", topic="Budgets"
    ).get_data(as_text=True)
    server.shutdown()
    assert len(asked) == 3
    assert "overloaded after several tries" in page


def testRateLimitAndServerErrorsAreStillShown(app, monkeypatch):
    def broken(prompt, schema):
        raise errors.ClientError(429, {"error": {"code": 429, "message": "slow down"}})

    app.config["APIKEY"] = "key"
    monkeypatch.setattr(generator, "ask", broken)
    cid = course(app, status=CourseStatus.DRAFT)[0]
    page = send(signin(app, "designer"), f"/courses/{cid}/outline/generate").get_data(as_text=True)
    assert "AI generation failed" in page
    with app.app_context():
        assert OutlineDraft.query.count() == 0
        assert ChatLog.query.count() == 0


def testAiProblemsAreShownPlainly(app, monkeypatch):
    def broken(*parts):
        raise errors.ClientError(400, {"error": {"code": 400, "message": "secret-detail"}})

    cid = course(app, status=CourseStatus.REVIEW)[0]
    upload(app, cid, "Budgets plan spending.")
    publish(signin(app, "sponsor"), cid)
    app.config["APIKEY"] = "key"
    monkeypatch.setattr(generator, "ask", broken)
    page = send(
        signin(app, "learner"), f"/courses/{cid}/ask", question="what do budgets plan"
    ).get_data(as_text=True)
    assert "The AI was not fully available just now" in page
    assert "Budgets plan spending." in page
    assert "secret-detail" not in page
    assert "sent to Google" in page
    with app.app_context():
        assert "secret-detail" in AuditLog.query.filter_by(action="chatbotQuery").one().details


def testAiMustGiveWhatWasAsked():
    def made(i):
        return {"question": f"Q{i}", "options": ["a", "b"], "correctIndex": 0}

    with pytest.raises(ValueError, match="only 2 of the 3"):
        generator.checkQuiz([made(1), made(2)], 3)
    with pytest.raises(ValueError, match="option twice"):
        generator.checkQuiz([{**made(1), "options": ["a", "A "]}])
    with pytest.raises(ValueError, match="same title"):
        generator.checkOutline([{"title": "A", "summary": "s"}, {"title": "a", "summary": "s"}])
    with pytest.raises(ValueError, match="longer than 200"):
        generator.checkOutline([{"title": "x" * 201, "summary": "s"}])
    with pytest.raises(ValueError, match="only 1 of the 2"):
        generator.checkOutline([{"title": "A", "summary": "s"}], 2)


def testExtraAiQuestionsAreTrimmed(app, monkeypatch):
    app.config["APIKEY"] = "key"
    made = [{"question": f"Q{i}", "options": ["a", "b"], "correctIndex": 0} for i in range(5)]
    monkeypatch.setattr(generator, "ask", lambda prompt, schema: {"questions": made})
    with app.app_context():
        assert len(generator.generateQuiz("T", "C", 2, "Advanced")["questions"]) == 2


def testTemplateQuizComesFromTheModule(app):
    content = "Budgets plan future spending. Revenue minus expenses gives profit. Auditors check accounts every year."
    with app.app_context():
        questions = generator.generateQuiz("Finance", content, 4)["questions"]
        assert len(generator.checkQuiz(questions)) == 4
        for q in questions:
            answer = q["options"][q["correctIndex"]]
            sentence = q["question"].split("module? ")[1]
            assert any(
                sentence.lower() == s.lower().replace(answer, "_____")
                for s in generator.sentences(content)
            )
        assert len({q["correctIndex"] for q in questions}) > 1
        with pytest.raises(ValueError, match="more text"):
            generator.generateQuiz("Finance", "", 3)


def testTemplateQuizProblemIsExplained(app):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    with app.app_context():
        db.session.get(Module, mids[0]).content = ""
        db.session.commit()
    page = send(
        signin(app, "designer"), f"/courses/{cid}/modules/{mids[0]}/quiz/generate"
    ).get_data(as_text=True)
    assert "No draft could be made: the module needs more text" in page


@pytest.mark.parametrize(
    "asked, made", [("0", 1), ("1", 1), ("8", 8), ("9", 8), ("x", 4), (None, 4)]
)
def testOutlineSizeIsLimited(app, asked, made):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    fields = {"numModules": asked} if asked else {}
    send(
        signin(app, "designer"),
        f"/courses/{cid}/outline/generate",
        topic="Tax and budgets",
        **fields,
    )
    with app.app_context():
        modules = OutlineDraft.query.one().modulesJson
        assert len(generator.checkOutline(modules, made)) == made


@pytest.mark.parametrize("asked, made", [("0", 1), ("6", 6), ("7", 6), ("x", 3), (None, 3)])
def testQuizSizeIsLimited(app, asked, made):
    cid, mids = course(app, status=CourseStatus.DRAFT)
    with app.app_context():
        db.session.get(
            Module, mids[0]
        ).content = "Budgets plan future spending. Revenue minus expenses gives profit. Auditors check accounts every year."
        db.session.commit()
    fields = {"numQuestions": asked} if asked else {}
    send(signin(app, "designer"), f"/courses/{cid}/modules/{mids[0]}/quiz/generate", **fields)
    with app.app_context():
        assert len(QuizDraft.query.one().questionsJson) == made


def testBrokenAiRepliesAreRefused(app, monkeypatch):
    app.config["APIKEY"] = "key"
    cid, mids = course(app, status=CourseStatus.DRAFT)
    client = signin(app, "designer")
    for text in [
        '{"modules": "text"}',
        '{"modules": [], "questions": []}',
        "[]",
        "{",
        '{"modules": ["x"], "questions": ["x"]}',
        "{}",
    ]:
        monkeypatch.setattr(generator, "reply", lambda *parts: text)
        for url in [
            f"/courses/{cid}/outline/generate",
            f"/courses/{cid}/modules/{mids[0]}/quiz/generate",
        ]:
            assert "AI generation failed" in send(client, url, topic="T").get_data(as_text=True), (
                text
            )
    with app.app_context():
        assert OutlineDraft.query.count() + QuizDraft.query.count() == 0
        logged = (
            AuditLog.query.filter_by(actorId=uid("designer"))
            .filter(AuditLog.action != "login")
            .all()
        )
        assert [e.action for e in logged] == ["generateOutlineFailed", "generateQuizFailed"] * 6
        assert "Expecting" in logged[6].details


def testTemplateChoicesHaveOneRightAnswer(app):
    content = "Budgets plan future spending. Revenue minus expenses gives profit. Auditors check accounts every year."
    with app.app_context():
        for q in generator.generateQuiz("Finance", content, 6)["questions"]:
            answer = q["options"].pop(q["correctIndex"])
            assert len(q["options"]) == 3
            sentence = q["question"].replace("_____", answer).lower()
            assert not [o for o in q["options"] if o in sentence]
        assert generator.generateQuiz("Tax", "Saving helps.", 1)["questions"]
        with pytest.raises(ValueError, match="more text"):
            generator.generateQuiz("Tax", "Saving", 1)


def testBusyThenSilentAiSharesOneTimeLimit(app, monkeypatch):
    def slow(request, respond):
        asked.append(1)
        time.sleep(1.5 if len(asked) == 1 else 6)
        respond("503 Busy", [])
        return []

    asked = []
    server = make_server("127.0.0.1", 0, slow)
    Thread(target=server.serve_forever, daemon=True).start()
    limit = types.HttpOptions(
        base_url=f"http://127.0.0.1:{server.server_port}",
        timeout=4000,
        retry_options=types.HttpRetryOptions(
            attempts=3, http_status_codes=[503], initial_delay=0.1, jitter=0
        ),
    )
    monkeypatch.setattr(generator, "RETRY", limit)
    monkeypatch.setattr(generator, "PATIENCE", 3)
    app.config["APIKEY"] = "key"
    started = time.monotonic()
    with app.app_context(), pytest.raises(generator.FAILURES):
        generator.reply("hello")
    assert time.monotonic() - started < 4.5
    assert len(asked) == 2
