"""Forgiving search: ignores case, accents and punctuation ("repo" finds "R.E.P.O.") and tolerates small typos
("fiev" finds "five"). Every word typed has to match somewhere.
"""
import re
import unicodedata


def squash(text):
    """Lower case, no accents, letters and digits only."""
    plain = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in plain.casefold() if c.isalnum())


def words(text):
    """The words of a text, both whole ("R.E.P.O" -> "repo") and split at punctuation ("time-left" -> "time", "left")."""
    out = set()
    for chunk in str(text).split():
        out.add(squash(chunk))
        out.update(squash(part) for part in re.split(r"[\W_]+", chunk))
    out.discard("")
    return out


def allowed_typos(word):
    if len(word) < 4 or word.isdigit():             # short words and numbers would match nearly anything
        return 0
    return 1 if len(word) < 8 else 2


def distance(typed, word, prefix=False):
    """Edits (insert, delete, replace, swap two neighbours) from `typed` to `word`; with prefix=True, to the
    closest beginning of `word`, so a half-typed word with a slip in it still matches."""
    before, previous = None, list(range(len(word) + 1))
    for i in range(1, len(typed) + 1):
        row = [i] + [0] * len(word)
        for j in range(1, len(word) + 1):
            row[j] = min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (typed[i - 1] != word[j - 1]))
            if i > 1 and j > 1 and typed[i - 1] == word[j - 2] and typed[i - 2] == word[j - 1]:
                row[j] = min(row[j], before[j - 2] + 1)
        before, previous = previous, row
    return min(previous) if prefix else previous[-1]


def matches(query, titles, texts=()):
    """titles (names, ids) are also searched with their spaces removed; texts (descriptions) word by word."""
    wanted = [w for w in (squash(part) for part in query.split()) if w]
    joined = [squash(t) for t in titles]
    known = set()
    for t in list(titles) + list(texts):
        known |= words(t)

    def found(q):
        if any(q in t for t in joined) or any(q in w for w in known):
            return True
        limit = allowed_typos(q)
        return bool(limit) and any(
            abs(len(w) - len(q)) <= limit and distance(q, w) <= limit
            or len(q) >= 5 and len(w) > len(q) and distance(q, w, prefix=True) <= limit
            for w in known)
    return all(found(q) for q in wanted)
