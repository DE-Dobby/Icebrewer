"""Search of a vector table by nearness of vectors and by words.

Nothing is indexed or cached. The words are counted while searching, so that the
answer is always that of the table as it is.
"""

import math
import os
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import pyarrow as pa
import pyarrow.compute as pc

from . import memory, storage
from . import vectors as model

# Scripts which are written without spaces or with endings attached: Thai, Lao,
# Myanmar, Hangul, Khmer, kana, Han.
JOINED = (
    (0x0E00, 0x0EFF),
    (0x1000, 0x109F),
    (0x1100, 0x11FF),
    (0x1780, 0x17FF),
    (0x19E0, 0x19FF),
    (0x2E80, 0x2FDF),
    (0x3005, 0x3007),
    (0x3021, 0x3029),
    (0x3040, 0x30FF),
    (0x3130, 0x318F),
    (0x31F0, 0x31FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xA960, 0xA97F),
    (0xA9E0, 0xA9FF),
    (0xAA60, 0xAA7F),
    (0xAC00, 0xD7FF),
    (0xF900, 0xFAFF),
    (0x1AFF0, 0x1B16F),
    (0x20000, 0x3FFFF),
)
# Everything which lies between two words of the other scripts.
BETWEEN = r"(?:[^\pL\pM\pN_]|[%s])+" % "".join(
    rf"\x{{{a:x}}}-\x{{{b:x}}}" for a, b in JOINED
)
ROWS = 10_000  # One slice of the table, counted or compared at a time.


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def terms(question):
    """The different words of a question, as (whole word, characters).

    A run of a joined script gives every pair of neighbouring characters, since
    "환불은" must be found by "환불". A run of one character gives itself.
    """
    runs, last = [], None
    for char in normalize(question):
        kind = None
        if char == "_" or unicodedata.category(char)[0] in "LMN":
            code = ord(char)
            kind = "joined" if any(a <= code <= b for a, b in JOINED) else "word"
        if kind and kind == last:
            runs[-1][1] += char
        elif kind:
            runs.append([kind, char])
        last = kind
    found = []
    for kind, run in runs:
        if kind == "word":
            found.append((True, run))
        else:
            found += [(False, run[i : i + 2]) for i in range(max(1, len(run) - 1))]
    return list(dict.fromkeys(found))


def _texts(data):
    """The text of each row, from the column which was embedded."""
    text = pa.nulls(len(data), pa.large_string())
    for name in pc.unique(data["vector_column"]).to_pylist():
        value = data[name].cast(pa.large_string())
        text = pc.if_else(pc.equal(data["vector_column"], name), value, text)
    return text


def _word_scores(texts, asked):
    """BM25 of every row for each question, a question being a list of terms."""
    import numpy as np

    n = len(texts)
    every = list(dict.fromkeys(term for question in asked for term in question))
    if not every:
        return [np.zeros(n) for _ in asked]
    words = [w for whole, w in every if whole]
    values = pa.array(words, pa.large_string())
    workers = min(6, os.cpu_count() or 1)
    size = max(1000, min(ROWS, -(-n // workers)))
    length = np.zeros(n)
    found = {term: ([], []) for term in every}  # The rows and how often.

    def count(start):
        """One slice of the table: its lengths, and where each term is."""
        piece = texts.slice(start, size).to_pylist()
        part = pa.array([normalize(t or "") for t in piece], pa.large_string())
        counted = []
        for term in every:
            if not term[0]:
                times = pc.count_substring(part, term[1])
                times = times.to_numpy(zero_copy_only=False)
                rows = np.flatnonzero(times)
                counted.append((term, rows, times[rows]))
        if words:
            # Only a row which has a word somewhere is worth taking apart.
            may = pc.match_substring(part, words[0])
            for word in words[1:]:
                may = pc.or_(may, pc.match_substring(part, word))
            may = np.flatnonzero(may.to_numpy(zero_copy_only=False))
            tokens = pc.split_pattern_regex(part.take(pa.array(may)), BETWEEN)
            which = pc.index_in(pc.list_flatten(tokens), value_set=values)
            of = pc.filter(pc.list_parent_indices(tokens), pc.is_valid(which))
            keys = may[of.to_numpy()] * len(words) + which.drop_null().to_numpy()
            keys, times = np.unique(keys, return_counts=True)
            rows, word = np.divmod(keys, len(words))
            for i, w in enumerate(words):
                counted.append(((True, w), rows[word == i], times[word == i]))
        return pc.utf8_length(part).to_numpy(), counted

    starts = range(0, n, size)
    with ThreadPoolExecutor(workers) as pool:
        for start, (lengths, counted) in zip(starts, pool.map(count, starts)):
            memory.check()
            length[start : start + len(lengths)] = lengths
            for term, rows, times in counted:
                if len(rows):
                    found[term][0].append(rows + start)
                    found[term][1].append(times)
    mean = length.mean() if n else 0
    scores = []
    for question in asked:
        memory.check(extra_bytes=n * 8)
        score = np.zeros(n)
        for term in question:
            rows, counts = found[term]
            if not rows:
                continue
            rows, tf = np.concatenate(rows), np.concatenate(counts).astype(float)
            idf = math.log(1 + (n - len(rows) + 0.5) / (len(rows) + 0.5))
            long = 1.2 * (0.25 + 0.75 * length[rows] / mean)
            score[rows] += idf * tf * 2.2 / (tf + long)
        scores.append(score)
    return scores


def _distances(column, vectors, dim):
    """Cosine distance of every row to each question vector, rows by questions."""
    import numpy as np

    asked = np.array(vectors, np.float64).reshape(len(vectors), dim)
    asked_norm = np.sqrt((asked * asked).sum(axis=1))
    memory.check(extra_bytes=len(column) * len(vectors) * 8)
    out = np.full((len(column), len(vectors)), np.nan)
    for start in range(0, len(column), ROWS):
        part = column.slice(start, ROWS)
        memory.check(extra_bytes=len(part) * dim * 8)
        flat = pc.list_flatten(part).to_numpy()
        rows = flat.reshape(len(part), dim).astype(np.float64)
        norm = np.sqrt((rows * rows).sum(axis=1))
        with np.errstate(invalid="ignore", divide="ignore"):
            near = 1 - rows @ asked.T / np.outer(norm, asked_norm)
        # A vector of zeros has no direction. Rounded, so that two equal rows
        # are equally near wherever the processor adds them up.
        out[start : start + len(part)] = near.round(12) + 0.0  # Not -0.0.
    return out


def _fixed_order(data, texts):
    """The place of each row among rows which score the same."""
    import numpy as np

    keys = {
        name: data[name]
        for name in ("path", "position", "piece_id")
        if name in data.column_names and not pa.types.is_nested(data[name].type)
    }
    keys["text"] = texts
    order = pc.sort_indices(pa.table(keys), [(name, "ascending") for name in keys])
    place = np.empty(len(data), np.int64)
    place[order.to_numpy()] = np.arange(len(data))
    return place


def _order(data, vectors, questions, limit):
    import numpy as np

    dim = model.validate(data).dimension
    n = len(data)
    if not n:
        return [([], [], []) for _ in questions]
    texts = _texts(data)
    fixed = _fixed_order(data, texts)
    distances = _distances(data["vector"], vectors, dim)
    scores = _word_scores(texts, [terms(q) for q in questions])
    out = []
    for i, words in enumerate(scores):
        memory.check(extra_bytes=n * 48)
        near = distances[:, i]
        # Joined by rank: 1 / (60 + place), by vector and, for a row which holds
        # a word of the question, by words.
        score = np.zeros(n)
        by_meaning = np.lexsort((fixed, near))
        score[by_meaning] = 1 / np.arange(61, 61 + n)
        held = np.flatnonzero(words > 0)
        held = held[np.lexsort((fixed[held], near[held], -words[held]))]
        score[held] += 1 / np.arange(61, 61 + len(held))
        best = np.lexsort((fixed, near, -score))[:limit]
        # The place of each chosen row in the two orders which were joined.
        meaning, word = np.empty(n, np.int64), np.zeros(n, np.int64)
        meaning[by_meaning] = np.arange(1, n + 1)
        word[held] = np.arange(1, len(held) + 1)
        places = [
            {"meaning": a, "words": b or None}
            for a, b in zip(meaning[best].tolist(), word[best].tolist())
        ]
        out.append((best.tolist(), near[best].tolist(), places))
    return out


def ranked(data, vectors, questions, limit):
    """For each question the row numbers of the best pieces, best first.

    ``data`` is a vector table in Arrow, ``vectors`` the vector of each question
    as ``encoded`` gives them.
    """
    return [rows for rows, _, _ in _order(data, vectors, questions, limit)]


def source(row, words):
    """Where a piece stands, as a search names it: path · heading · page."""
    page = row.get("page")
    if page is not None:
        slide = str(row["path"]).lower().endswith(".pptx")
        page = words["searchSlide" if slide else "searchPage"].format(page=page)
    place = (row["path"], row.get("heading"), page)
    return " · ".join(str(part) for part in place if part not in (None, ""))


def encoded(questions, made):
    """The vector of each question, by the model ``made`` of the table."""
    found = []
    for question in questions:
        # Half of an emoji, or bytes of a command line which are not UTF-8,
        # are no text for the model.
        question = question.encode("utf-8", "replace").decode()
        try:
            ids = model.tokens(made, question, 1, "query: ")
        except ValueError as exc:
            if f"{made.limit} tokens" not in str(exc):
                raise
            raise ValueError(
                f"The search query is longer than {made.limit} tokens. Use fewer words"
            ) from None
        # One at a time, so that a question has the same vector in any company.
        found.append(model.encode(made, [ids])[0])
    return found


def search(cat, table, question, limit=5, snapshot=None):
    if type(limit) is not int or limit < 1:
        raise ValueError("Expected a positive limit")
    if not question.strip():
        raise ValueError("Enter words to search for")
    target = cat.load_table(storage.name(table))
    memory.step(table)
    pin = storage.snapshot_id(target, snapshot)
    with storage.reading(table, target):
        data = model.stored(target, pin)
    if "vector" not in data.column_names:
        raise ValueError(
            f"Table {table} has no vectors. Search a table loaded after an Embed step"
        )
    if not len(data):
        return []
    made = model.validate(data)  # Before the model is loaded.
    [(rows, distances, places)] = _order(
        data, encoded([question], made), [question], limit
    )
    more = [name for name in ("heading", "page") if name in data.column_names]
    return [
        {
            "distance": None if math.isnan(distance) else distance,
            "text": r[r["vector_column"]],
            "path": r.get("path"),
            "piece_id": r.get("piece_id"),
            **{name: r[name] for name in more},
            "places": place,
        }
        for r, distance, place in zip(
            data.take(pa.array(rows)).to_pylist(), distances, places
        )
    ]
