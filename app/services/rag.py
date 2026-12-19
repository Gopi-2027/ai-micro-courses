import math
import re
from array import array
from collections import Counter
from textwrap import wrap

from app.models import countTerms
from app.services import generator
from app.services.words import sentences, terms

QUICK = 5
SIZE = 600


def chunkText(text, size=SIZE):
    chunks = []
    current = ""
    for paragraph in re.split(r"\n\s*\n", text or ""):
        gap = "\n\n"
        last = ""
        for sentence in sentences(paragraph):
            for piece in wrap(sentence, size):
                if current and len(current) + len(gap) + len(piece) > size:
                    chunks.append(current)
                    current = f"{last} {piece}" if last and len(last) + len(piece) < size else piece
                else:
                    current = f"{current}{gap}{piece}" if current else piece
                gap = " "
                last = piece
    if current:
        chunks.append(current)
    return chunks


def retrieve(chunks, question, topK=3):
    asked = set(terms(question))
    counted = [(c, getattr(c, "terms", None) or countTerms(c.text)) for c in chunks]
    sizes = [sum(counts.values()) for _, counts in counted]
    average = sum(sizes) / len(sizes) if sizes else 0
    spread = Counter(t for _, counts in counted for t in asked if t in counts)
    scored = []
    for (chunk, counts), size in zip(counted, sizes):
        score = 0
        for term in asked & counts.keys():
            rarity = math.log(1 + (len(counted) - spread[term] + 0.5) / (spread[term] + 0.5))
            score += (
                rarity * counts[term] * 2.5 / (counts[term] + 1.5 * (0.25 + 0.75 * size / average))
            )
        if score:
            scored.append((chunk, score))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:topK]


def nearest(chunks, question, topK=3):
    ready = [c for c in chunks if getattr(c, "vector", None)]
    if not ready or not terms(question):
        return []
    client = generator.connect(QUICK)
    asked = generator.fetchVectors(client, [f"task: question answering | query: {question}"])[0]
    scored = [(c, math.sumprod(asked, array("f", c.vector))) for c in ready]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:topK]
