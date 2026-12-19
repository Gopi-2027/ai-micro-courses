import re

STOPWORDS = set(
    [
        "a",
        "about",
        "all",
        "also",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "cannot",
        "could",
        "define",
        "describe",
        "did",
        "do",
        "does",
        "each",
        "every",
        "example",
        "explain",
        "find",
        "for",
        "from",
        "get",
        "give",
        "had",
        "has",
        "have",
        "he",
        "her",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "kind",
        "know",
        "learn",
        "many",
        "may",
        "me",
        "mean",
        "means",
        "more",
        "most",
        "much",
        "must",
        "my",
        "no",
        "not",
        "of",
        "often",
        "on",
        "one",
        "or",
        "our",
        "please",
        "shall",
        "she",
        "should",
        "show",
        "so",
        "some",
        "such",
        "sort",
        "tell",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "type",
        "up",
        "us",
        "use",
        "used",
        "using",
        "vs",
        "want",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    ]
)

ENDINGS = [("ied", "y"), ("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")]


def tokenize(text):
    words = re.findall(r"[^\W_]+(?:[&-][^\W_]+)*[+#]*", (text or "").lower())
    return [w for w in words if w not in STOPWORDS and (len(w) > 1 or w.isdigit())]


def stem(word):
    if len(word) < 4:
        return word
    for ending, swap in ENDINGS:
        if word.endswith(ending) and not word.endswith("ss") and len(word) - len(ending) > 1:
            word = word[: -len(ending)] + swap
            break
    if word[-1] == word[-2]:
        word = word[:-1]
    return word.rstrip("e")


def terms(text):
    return [stem(w) for w in tokenize(text)]


def sentences(text):
    return [" ".join(s.split()) for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def plural(count, word, many=None):
    return f"{count} {word if count == 1 else many or word + 's'}"
