import json
import socket
import time
from array import array

import pytest

from app.extensions import db
from app.models import AuditLog, CourseStatus, MaterialChunk
from app.services import chat, generator, rag
from common import (
    ask,
    chunk,
    course,
    meaningOf,
    publish,
    see,
    send,
    signin,
    status,
    upload,
)

SHEET = "A balance sheet lists assets and liabilities."


OTHERS = "Staff get leave every summer.\n\n" + "Budgets plan spending. " * 60


def taught(app, *texts):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    for text in texts:
        upload(app, cid, text)
    publish(signin(app, "sponsor"), cid)
    return cid


def textsSent(google):
    return [
        r["content"]["parts"][0]["text"].split(" | text: ")[-1]
        for p, body in google.asked
        if "Embed" in p
        for r in body["requests"]
    ]


def testQuestionInOtherWordsIsAnswered(app, google):
    cid = taught(app, OTHERS, SHEET)
    google.reply = {"found": True, "answer": "Assets and liabilities.", "quote": SHEET}
    page, log = ask(app, cid, "which belongings and debts must a firm report")
    assert not log.usedFallback and log.answer.startswith("Assets and liabilities.")
    assert log.matchedMaterialTitle == "Notes" and SHEET in log.answer
    assert "not fully available" not in page and "0% of your key words" not in page
    prompt = google.asked[-1][1]["contents"][0]["parts"][0]["text"]
    assert prompt.index(SHEET) < prompt.index("Budgets") and prompt.count(SHEET) == 1


def testWordMatchesAreStillReadBesideMeaning(app, google):
    cid = taught(
        app,
        SHEET,
        "Owners record debts.",
        "Debts are owed.",
        "Belongings are owned.",
        "Zebras pay tax.",
    )
    ask(app, cid, "do zebras owe debts on belongings")
    prompt = google.asked[-1][1]["contents"][0]["parts"][0]["text"]
    assert "Zebras pay tax." in prompt


@pytest.mark.parametrize(
    "reply",
    [
        {"found": False, "answer": "", "quote": ""},
        {"found": True, "answer": "Paris is the capital.", "quote": SHEET},
        {
            "found": True,
            "answer": "Assets and liabilities.",
            "quote": "A firm must report its debts.",
        },
    ],
)
def testMeaningSearchStillNeedsProof(app, google, reply):
    cid = taught(app, SHEET)
    google.reply = reply
    page, log = ask(app, cid, "what is the capital of France")
    assert log.usedFallback and log.answer == chat.FALLBACK
    assert "not fully available" not in page


def testMeaningSearchReadsOnlyApprovedMaterial(app, google):
    cid = taught(app, "Staff get leave every summer.")
    upload(app, cid, SHEET)
    with app.app_context():
        assert all(c.vector for c in MaterialChunk.query.all())
    ask(app, cid, "which belongings must a firm report")
    assert SHEET not in json.dumps(google.asked[-1][1])


def testBrokenMeaningSearchFallsBackToWords(app, google):
    cid = taught(app, SHEET)
    google.broken = {"search": 0}
    google.reply = {"found": True, "answer": "Assets and liabilities.", "quote": SHEET}
    page, log = ask(app, cid, "what does a balance sheet list")
    assert not log.usedFallback and "not fully available" not in page
    page, log = ask(app, cid, "which belongings must a firm report")
    assert log.usedFallback and "not fully available" in page and "slow down" not in page
    with app.app_context():
        assert all(
            "slow down" in e.details for e in AuditLog.query.filter_by(action="chatbotQuery")
        )


def testUploadSurvivesABrokenMeaningSearch(app, google, monkeypatch):
    monkeypatch.setattr(generator, "BATCH", 2)
    cid = course(app, status=CourseStatus.DRAFT)[0]
    google.broken = {"search": 2}
    upload(app, cid, "Budgets plan spending. " * 130)
    with app.app_context():
        total = MaterialChunk.query.count()
        assert total > 4 and [bool(c.vector) for c in MaterialChunk.query].count(True) == 2
    assert f"not ready for meaning search: {total - 2}." in see(
        app, "designer", f"/courses/{cid}/materials"
    )
    google.broken = {}
    page = send(signin(app, "designer"), f"/courses/{cid}/materials/prepare").get_data(as_text=True)
    assert "Meaning search is ready" in page and "Prepare the rest" not in page
    with app.app_context():
        assert all(len(c.vector) == generator.WIDTH * 4 for c in MaterialChunk.query)


def testPreparingDoesNotChangeWhatWasApproved(app, google):
    app.config["APIKEY"] = ""
    cid = taught(app, SHEET)
    assert google.asked == [] and "Meaning search" not in see(
        app, "designer", f"/courses/{cid}/materials"
    )
    app.config["APIKEY"] = "key"
    send(signin(app, "designer"), f"/courses/{cid}/materials/prepare")
    sent = google.asked[0][1]["requests"]
    assert [r["content"]["parts"][0]["text"] for r in sent] == [f"title: Notes | text: {SHEET}"]
    assert sent[0]["outputDimensionality"] == generator.WIDTH
    assert status(app, cid) == CourseStatus.PUBLISHED
    google.reply = {"found": True, "answer": "Assets and liabilities.", "quote": SHEET}
    assert not ask(app, cid, "which belongings must a firm report")[1].usedFallback


def testWrongSizedVectorsAreRefused(app, google, monkeypatch):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    google.meaning = lambda text: [1.0]
    upload(app, cid, SHEET)
    with app.app_context():
        assert MaterialChunk.query.one().vector is None


def testSilentMeaningSearchIsCutShort(app, monkeypatch):
    server = socket.create_server(("127.0.0.1", 0))
    monkeypatch.setattr(
        generator,
        "RETRY",
        generator.RETRY.model_copy(
            update={"base_url": f"http://127.0.0.1:{server.getsockname()[1]}"}
        ),
    )
    monkeypatch.setattr(rag, "QUICK", 1)
    app.config["APIKEY"] = "key"
    started = time.monotonic()
    notes = chunk(SHEET)
    notes.vector = bytes(generator.WIDTH * 4)
    with app.app_context():
        reply = chat.answer([notes], "which belongings must a firm report")
    server.close()
    assert reply["usedFallback"] and "meaning search failed" in reply["error"]
    assert time.monotonic() - started < 3


def testUploadSendsOnlyTheNewText(app, google):
    app.config["APIKEY"] = ""
    cid = course(app, status=CourseStatus.DRAFT)[0]
    upload(app, cid, "Pat earns 90000 pounds.")
    app.config["APIKEY"] = "key"
    upload(app, cid, SHEET)
    assert textsSent(google) == [SHEET]
    page = see(app, "designer", f"/courses/{cid}/materials")
    assert (
        "Chunks not ready for meaning search: 1." in page
        and "Preparing them sends their text to Google" in page
    )


def testRemovedMaterialLearnersStillSearchIsPrepared(app, google):
    app.config["APIKEY"] = ""
    cid = taught(app, SHEET)
    upload(app, cid, "Never approved.")
    for number in [1, 2]:
        send(signin(app, "designer"), f"/courses/{cid}/materials/{number}/delete")
    app.config["APIKEY"] = "key"
    assert "Chunks not ready for meaning search: 1." in see(
        app, "designer", f"/courses/{cid}/materials"
    )
    send(signin(app, "designer"), f"/courses/{cid}/materials/prepare")
    assert textsSent(google) == [SHEET]
    google.reply = {"found": True, "answer": "Assets and liabilities.", "quote": SHEET}
    assert not ask(app, cid, "which belongings must a firm report")[1].usedFallback


def testLearnerIsToldWhatTheAiMissed(app, google):
    cid = taught(app, SHEET)
    google.broken = {"search": 0}
    page, log = ask(app, cid, "what does a balance sheet list")
    assert log.usedFallback and "could not answer" not in page
    assert "only matching words were checked" in page


def testAmountQuestionsNeedANumberFromTheAi(app, google):
    cid = taught(app, "Staff get leave every summer. Managers get 30 days of leave.")
    google.reply = {
        "found": True,
        "answer": "Staff get leave every summer.",
        "quote": "Staff get leave every summer.",
    }
    assert ask(app, cid, "how many days of leave do staff get")[1].usedFallback
    assert not ask(app, cid, "when do staff get leave")[1].usedFallback
    google.reply = {
        "found": True,
        "answer": "Managers get 30 days.",
        "quote": "Managers get 30 days of leave.",
    }
    assert not ask(app, cid, "how many days of leave do managers get")[1].usedFallback


def testAFailureDoesNotAlwaysStopAtTheSameChunk(app, monkeypatch):
    def embed(texts, patience):
        for text in texts:
            if "slow" in text:
                raise ValueError("slow")
            yield array("f", [1])

    cid = course(app, status=CourseStatus.DRAFT)[0]
    for text in ["This is slow.", "Budgets plan spending.", "Auditors check accounts.", SHEET]:
        upload(app, cid, text)
    app.config["APIKEY"] = "key"
    monkeypatch.setattr(generator, "embed", embed)
    client = signin(app, "designer")
    for _ in range(60):
        send(client, f"/courses/{cid}/materials/prepare")
    with app.app_context():
        assert [c.text for c in MaterialChunk.query.filter(MaterialChunk.vector.is_(None))] == [
            "This is slow."
        ]


def testWithoutAKeyMeaningSearchStaysOut(app, google):
    app.config["APIKEY"] = ""
    cid = course(app, status=CourseStatus.DRAFT)[0]
    pages = upload(app, cid, SHEET).get_data(as_text=True) + see(
        app, "designer", f"/courses/{cid}/materials"
    )
    pages += send(signin(app, "designer"), f"/courses/{cid}/materials/prepare").get_data(
        as_text=True
    )
    assert google.asked == [] and "eaning search" not in pages
    with app.app_context():
        assert AuditLog.query.filter_by(action="prepareSearch").count() == 0


def testQuestionsAreSentInTheSearchFormat(app, google):
    cid = taught(app, SHEET)
    google.asked.clear()
    ask(app, cid, "what is it")
    assert google.asked == []
    ask(app, cid, "what does a balance sheet list")
    (_, search), (_, answer) = google.asked
    assert (
        search["requests"][0]["content"]["parts"][0]["text"]
        == "task: question answering | query: what does a balance sheet list"
    )
    assert answer["contents"][0]["parts"][0]["text"].count(SHEET) == 1


def testEveryAiFailureIsLogged(app, google):
    google.broken = {"search": 0, "answer": 0}
    cid = taught(app, SHEET)
    with app.app_context():
        assert "0 of 1 chunk (429" in AuditLog.query.filter_by(action="prepareSearch").one().details
        MaterialChunk.query.update({"vector": bytes(generator.WIDTH * 4)})
        db.session.commit()
    ask(app, cid, "what does a balance sheet list")
    with app.app_context():
        details = AuditLog.query.filter_by(action="chatbotQuery").one().details
    assert "meaning search failed" in details and "AI answer failed" in details


def testPreparingStaysInsideTheCourse(app, google):
    app.config["APIKEY"] = ""
    first = taught(app, SHEET)
    taught(app, "Budgets plan spending.")
    app.config["APIKEY"] = "key"
    assert "Prepare the rest" in see(app, "designer", f"/courses/{first}/materials")
    page = see(app, "sponsor", f"/courses/{first}/materials")
    assert "not ready for meaning search: 1." in page and "Prepare the rest" not in page
    send(signin(app, "designer"), f"/courses/{first}/materials/prepare")
    assert textsSent(google) == [SHEET]


@pytest.mark.parametrize("bad", ["refused", "blank"])
def testOnlyTheRefusedChunksAreLeftOut(app, google, bad):
    google.refuse = lambda text: "refused" in text
    cid = course(app, status=CourseStatus.DRAFT)[0]
    lines = [
        f"Line {i} {bad if i in (0, 70, 71, 249) else 'fine'} " + "word " * 100 for i in range(250)
    ]
    page = upload(app, cid, "\n\n".join(lines)).get_data(as_text=True)
    assert "AI could not read: 4." in page and "Chunks not ready for meaning search: 4." in page
    with app.app_context():
        assert MaterialChunk.query.count() == 250
        left = MaterialChunk.query.filter(MaterialChunk.vector.is_(None)).order_by(MaterialChunk.id)
        assert [c.text.split()[1] for c in left] == ["0", "70", "71", "249"]
        for c in MaterialChunk.query.filter(MaterialChunk.vector.isnot(None)):
            assert array("f", c.vector).tolist() == array("f", meaningOf(c.text)).tolist()
        assert (
            "246 of 250 chunks, 4 refused"
            in AuditLog.query.filter_by(action="prepareSearch").one().details
        )
    assert len(google.asked) < 80


def testAWrongKeyStopsEarly(app, google):
    google.refuse = lambda text: True
    cid = course(app, status=CourseStatus.DRAFT)[0]
    page = upload(app, cid, "\n\n".join(f"Line {i} " + "word " * 100 for i in range(250))).get_data(
        as_text=True
    )
    assert "not allowed" in page and "could not read" not in page
    assert len(google.asked) < 10
    with app.app_context():
        assert (
            "0 of 250 chunks (400" in AuditLog.query.filter_by(action="prepareSearch").one().details
        )


@pytest.mark.parametrize("code, tries", [(429, 1), (503, 3)])
def testABusyAiIsNotBlamedOnTheText(app, google, code, tries):
    google.broken, google.code = {"search": 0}, code
    cid = course(app, status=CourseStatus.DRAFT)[0]
    assert "slow down" in upload(
        app, cid, "\n\n".join(f"Line {i} " + "word " * 100 for i in range(150))
    ).get_data(as_text=True)
    assert len(google.asked) == tries
