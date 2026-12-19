import json
import re
from array import array
from itertools import chain
from time import monotonic

import httpx2
from flask import current_app
from google import genai
from google.genai import errors, types

from app.models import LEVELS
from app.services.words import plural, sentences, tokenize

FAILURES = (errors.APIError, httpx2.HTTPError, ValueError)

BUSY = 503
LIMITED = 429
PATIENCE = 20

EMBEDDER = "gemini-embedding-2"
WIDTH = 768
BATCH = 100

RETRY = types.HttpOptions(
    timeout=PATIENCE * 1000,
    retry_options=types.HttpRetryOptions(attempts=3, http_status_codes=[BUSY]),
)

STAGES = ["Foundations", "Core Concepts", "Applied Practice", "Review and Next Steps"]

OUTLINE = {
    "type": "object",
    "properties": {
        "modules": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "summary": {"type": "string"}},
                "required": ["title", "summary"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["modules"],
    "additionalProperties": False,
}

QUIZ = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "correctIndex": {"type": "integer"},
                },
                "required": ["question", "options", "correctIndex"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["questions"],
    "additionalProperties": False,
}


def filled(value):
    return isinstance(value, str) and bool(value.strip())


def checkOutline(modules, count=1):
    if not isinstance(modules, list) or not modules:
        raise ValueError("there are no modules")
    for module in modules:
        if (
            not isinstance(module, dict)
            or not filled(module.get("title"))
            or not filled(module.get("summary"))
        ):
            raise ValueError("a module has no title or summary")
        if len(module["title"]) > 200:
            raise ValueError("a module title is longer than 200 characters")
    if len({module["title"].strip().lower() for module in modules}) < len(modules):
        raise ValueError("two modules have the same title")
    if len(modules) < count:
        raise ValueError(
            f"there are only {len(modules)} of the {plural(count, 'module')} asked for"
        )
    return modules


def checkQuiz(questions, count=1):
    if not isinstance(questions, list) or not questions:
        raise ValueError("there are no questions")
    for question in questions:
        if not isinstance(question, dict) or not filled(question.get("question")):
            raise ValueError("a question has no text")
        options = question.get("options")
        if not isinstance(options, list) or len(options) < 2 or not all(filled(o) for o in options):
            raise ValueError("a question has a blank option or fewer than two options")
        if len({o.strip().lower() for o in options}) < len(options):
            raise ValueError("a question has the same option twice")
        correct = question.get("correctIndex")
        if type(correct) is not int or not 0 <= correct < len(options):
            raise ValueError("a question has no correct answer chosen")
    if len({question["question"].strip().lower() for question in questions}) < len(questions):
        raise ValueError("the same question appears twice")
    if len(questions) < count:
        raise ValueError(
            f"there are only {len(questions)} of the {plural(count, 'question')} asked for"
        )
    return questions


def connect(patience):
    started = monotonic()

    def giveUp(request):
        left = patience - (monotonic() - started)
        if left <= 0:
            raise ValueError("the AI took too long to reply")
        request.extensions["timeout"] = dict.fromkeys(("connect", "read", "write", "pool"), left)

    options = RETRY.model_copy(update={"client_args": {"event_hooks": {"request": [giveUp]}}})
    return genai.Client(api_key=current_app.config["APIKEY"], http_options=options)


def fetchVectors(client, texts):
    batch = [types.Content(parts=[types.Part(text=text)]) for text in texts]
    config = types.EmbedContentConfig(output_dimensionality=WIDTH)
    response = client.models.embed_content(model=EMBEDDER, contents=batch, config=config)
    vectors = [array("f", found.values or []) for found in response.embeddings or []]
    if [len(vector) for vector in vectors] != [WIDTH] * len(batch):
        raise ValueError("the AI sent back the wrong number of vectors")
    return vectors


def skipRefused(client, texts):
    try:
        vectors = fetchVectors(client, texts)
    except (errors.APIError, ValueError) as error:
        if getattr(error, "code", None) in (LIMITED, BUSY):
            raise
        if len(texts) == 1:
            fetchVectors(client, ["hello"])
            vectors = [None]
        else:
            half = len(texts) // 2
            vectors = chain(skipRefused(client, texts[:half]), skipRefused(client, texts[half:]))
    yield from vectors


def embed(texts, patience):
    client = connect(patience)
    for start in range(0, len(texts), BATCH):
        yield from skipRefused(client, texts[start : start + BATCH])


def reply(prompt, schema=None, rules=None):
    client = connect(PATIENCE)
    config = types.GenerateContentConfig(system_instruction=rules)
    if schema:
        config.response_mime_type = "application/json"
        config.response_json_schema = schema
    response = client.models.generate_content(
        model=current_app.config["MODEL"], contents=prompt, config=config
    )
    reason = response.candidates[0].finish_reason if response.candidates else "blocked"
    if reason != types.FinishReason.STOP:
        raise ValueError(f"the AI stopped early ({reason})")
    text = response.text or ""
    if not text.strip():
        raise ValueError("the AI returned an empty response")
    return text


def ask(prompt, schema, rules=None):
    answer = json.loads(reply(prompt, schema, rules))
    if not isinstance(answer, dict):
        raise ValueError("the reply has the wrong shape")
    return answer


def overloaded(error):
    return error.code == BUSY


def topWords(text, limit=6):
    return list(dict.fromkeys(tokenize(text)))[:limit]


def generateOutline(topic, goals, level, numModules=4):
    if not current_app.config["APIKEY"]:
        return generateOutlineTemplate(topic, goals, level, numModules)
    prompt = (
        f"Propose {numModules} modules for a short micro-course.\n"
        f"Topic: {topic}\nLearner goals: {goals}\nLevel: {level}\n\n"
        "Give each module a title and a one or two sentence summary."
    )
    try:
        modules = ask(prompt, OUTLINE).get("modules")
    except errors.ServerError as error:
        if not overloaded(error):
            raise
        return {**generateOutlineTemplate(topic, goals, level, numModules), "busy": True}
    return {"source": "gemini", "modules": checkOutline(modules, numModules)[:numModules]}


def generateOutlineTemplate(topic, goals, level, numModules):
    topic = topic.strip() or "this course"
    keywords = topWords(f"{topic} {goals}") or [topic.lower()]

    modules = []
    for i in range(numModules):
        stage = STAGES[i % len(STAGES)]
        focus = keywords[i % len(keywords)]
        part = f" (part {i // len(STAGES) + 1})" if numModules > len(STAGES) else ""
        modules.append(
            {
                "title": f"{stage}: {focus.capitalize()}{part}",
                "summary": (
                    f"Covers {focus} at {level.lower()} level, building toward: "
                    f"{goals.strip() or topic}."
                ),
            }
        )
    return {"source": "template", "modules": modules}


def generateQuiz(moduleTitle, moduleContent, numQuestions=3, level=LEVELS[0]):
    if not current_app.config["APIKEY"]:
        return generateQuizTemplate(moduleTitle, moduleContent, numQuestions)
    prompt = (
        f"Write {numQuestions} different {level.lower()} level multiple-choice questions "
        "that can be answered from this module alone.\n"
        f"Module title: {moduleTitle}\nModule content: {moduleContent}\n\n"
        "Give each question four options and the zero-based index of the correct option."
    )
    try:
        questions = ask(prompt, QUIZ).get("questions")
    except errors.ServerError as error:
        if not overloaded(error):
            raise
        return {**generateQuizTemplate(moduleTitle, moduleContent, numQuestions), "busy": True}
    return {"source": "gemini", "questions": checkQuiz(questions, numQuestions)[:numQuestions]}


def generateQuizTemplate(moduleTitle, moduleContent, numQuestions):
    words = topWords(f"{moduleContent} {moduleTitle}", limit=40)
    gaps = list(
        dict.fromkeys(
            (sentence, word)
            for sentence in sentences(moduleContent)
            for word in topWords(sentence, limit=40)
            if len(word) > 3
        )
    )
    if len(words) < 3 or not gaps:
        raise ValueError("the module needs more text before a quiz can be made from it")

    questions = []
    step = max(1, len(gaps) // numQuestions)
    for i, (sentence, word) in enumerate(gaps[::step][:numQuestions]):
        wrong = [w for w in words if w != word and w not in tokenize(sentence)]
        wrong += [w for w in words if w != word and w not in wrong]
        options = wrong[:3]
        options.insert(i % (len(options) + 1), word)
        blanked = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", "_____", sentence, flags=re.IGNORECASE)
        questions.append(
            {
                "question": f"Which word completes this sentence from the module? {blanked}",
                "options": options,
                "correctIndex": options.index(word),
            }
        )
    return {"source": "template", "questions": questions}
