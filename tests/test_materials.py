from io import BytesIO

import pytest

from app.models import CourseStatus, Material, MaterialChunk
from app.services import rag
from common import course, publish, see, send, signin, upload


def testChunksKeepAllText():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(8))
    joined = " ".join(rag.chunkText(text))
    assert all(f"Paragraph {i}" in joined for i in range(8))


def testBadPdfIsRefused(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    page = send(
        signin(app, "designer"),
        f"/courses/{cid}/materials",
        title="P",
        file=(BytesIO(b"no"), "a.pdf"),
    )
    assert "read that PDF" in page.get_data(as_text=True)


def testSameMaterialIsStoredOnce(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    client = signin(app, "designer")
    for _ in range(2):
        send(
            client, f"/courses/{cid}/materials", title="Notes", pastedText="Budgets plan spending."
        )
    with app.app_context():
        assert Material.query.count() == 1


@pytest.mark.parametrize(
    "name, raw, message",
    [
        ("a.txt", b"", "That file is empty"),
        ("a.txt", b"\xff\x00\x81", "plain text"),
        ("a.exe", b"hello", "Unsupported file type"),
        ("a.pdf", b"not a pdf", "read that PDF"),
        ("a.txt", "Café budgets".encode("utf-16"), "indexed into 1 chunk"),
        ("a.md", b"\xef\xbb\xbfBudgets plan", "indexed into 1 chunk"),
    ],
)
def testUploadedFilesAreCheckedClearly(app, name, raw, message):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    page = (
        signin(app, "designer")
        .post(
            f"/courses/{cid}/materials",
            data={"csrf": "t", "title": "N", "file": (BytesIO(raw), name)},
            follow_redirects=True,
        )
        .get_data(as_text=True)
    )
    assert message in page
    with app.app_context():
        for m in Material.query.all():
            assert m.rawText in ("Café budgets", "Budgets plan")


def testPdfWithoutTextIsExplained(app):
    from pypdf import PdfWriter

    blank = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(blank)
    blank.seek(0)
    cid = course(app, status=CourseStatus.DRAFT)[0]
    page = (
        signin(app, "designer")
        .post(
            f"/courses/{cid}/materials",
            data={"csrf": "t", "title": "N", "file": (blank, "scan.pdf")},
            follow_redirects=True,
        )
        .get_data(as_text=True)
    )
    assert "may be a scan" in page


def testChatSearchReadsSavedTerms(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    upload(app, cid, "Budgets plan spending.")
    with app.app_context():
        assert MaterialChunk.query.one().terms == {"budget": 1, "plan": 1, "spend": 1}


def testSponsorCanReadChatbotMaterial(app):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    upload(app, cid, "Budgets plan spending.")
    with app.app_context():
        mid = Material.query.one().id
    url = f"/courses/{cid}/materials/{mid}"
    assert "Budgets plan spending." in see(app, "sponsor", url)
    assert signin(app, "designer2").get(url).status_code == 404
    assert signin(app, "learner").get(url).status_code == 302
    assert "Upload material" not in see(app, "sponsor", f"/courses/{cid}/materials")
    send(signin(app, "sponsor"), f"/courses/{cid}/materials", title="Own", pastedText="Own words")
    with app.app_context():
        assert Material.query.count() == 1


def testChunksEndAtSentences():
    text = "\n\n".join(
        " ".join(f"Sentence {p} {i} is here to fill the page." for i in range(30)) for p in range(3)
    )
    chunks = rag.chunkText(text)
    assert all(400 < len(c) <= rag.SIZE for c in chunks[:-1])
    assert all(c.startswith("Sentence") and c.endswith(".") for c in chunks)
    for before, after in zip(chunks, chunks[1:]):
        assert before.endswith(after.split(". ")[0] + ".") or "2 0 is" in after or "1 0 is" in after
    assert max(len(c) for c in rag.chunkText("word " * 400)) <= rag.SIZE
    assert rag.chunkText("") == []


def testMaterialNeedsATitleAndReadableText(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    for title, text, message in [
        ("", "words", "Enter a title"),
        ("N", "", "Upload a file or paste"),
        ("N", "a\x00b", "unreadable characters"),
    ]:
        assert message in upload(app, cid, text, title).get_data(as_text=True)
    with app.app_context():
        assert Material.query.count() == 0


def testRemovedMaterialNeverFreesItsNumber(app):
    cid = course(app, status=CourseStatus.REVIEW)[0]
    for text in ["Budgets plan spending.", "Budgets plan savings."]:
        upload(app, cid, text)
        with app.app_context():
            number = max(m.id for m in Material.query.all())
        send(signin(app, "designer"), f"/courses/{cid}/materials/{number}/delete")
    assert number == 2
    assert "Materials (0)" in see(app, "designer", f"/courses/{cid}")
    publish(signin(app, "sponsor"), cid)
    with app.app_context():
        assert Material.query.count() + MaterialChunk.query.count() == 0


def testLongTextCanBePasted(app):
    cid = course(app, status=CourseStatus.DRAFT)[0]
    client = signin(app, "designer")
    for size, code in [(4_500_000, 200), (5_500_000, 413)]:
        fields = {
            "csrf": "t",
            "title": "Long",
            "pastedText": "Budgets plan spending. " * (size // 23),
            "file": (BytesIO(b""), ""),
        }
        assert (
            client.post(f"/courses/{cid}/materials", data=fields, follow_redirects=True).status_code
            == code
        )
    with app.app_context():
        assert Material.query.count() == 1


def testPdfTextReachesTheChatbot(app):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for drawn in [
        b"(Budgets plan future spend-) Tj 0 -20 Td (ing.) Tj",
        b"(Auditors check accounts.) Tj",
    ]:
        page = writer.add_blank_page(width=300, height=300)
        words = DecodedStreamObject()
        words.set_data(b"BT /F 12 Tf 20 200 Td " + drawn + b" ET")
        page[NameObject("/Contents")] = writer._add_object(words)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject({NameObject("/F"): font}),
            }
        )
    made = BytesIO()
    writer.write(made)
    made.seek(0)
    cid = course(app, status=CourseStatus.DRAFT)[0]
    client = signin(app, "designer")
    client.post(
        f"/courses/{cid}/materials", data={"csrf": "t", "title": "N", "file": (made, "notes.PDF")}
    )
    with app.app_context():
        assert (
            Material.query.one().rawText
            == "Budgets plan future spending.\n\nAuditors check accounts."
        )
    for question in ["what do budgets plan", "what do auditors check"]:
        assert "Closest match" in send(client, f"/courses/{cid}/ask", question=question).get_data(
            as_text=True
        )
